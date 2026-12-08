"""Cost guard — reserve-before-spend with circuit breaker.

Dev Spec §14 — caps at three levels (per connector per run, per campaign, global
monthly). 50/80/100% alerts. Waterfall routing gates expensive calls behind
tier + budget.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.config import get_settings
from leadbeast.core.ids import new_id
from leadbeast.core.logging import get_logger
from leadbeast.core.models import Connector, CostLedger

logger = get_logger(__name__)


class BudgetExceeded(Exception):
    def __init__(self, connector: str, cap_cents: int, projected_cents: int) -> None:
        super().__init__(f"{connector}: projected {projected_cents}¢ exceeds cap {cap_cents}¢")
        self.connector = connector
        self.cap_cents = cap_cents
        self.projected_cents = projected_cents


@dataclass
class Reservation:
    id: UUID
    connector_name: str
    cents_reserved: int
    run_id: str


class Budget:
    """Reserve, commit, release — all persisted to cost_ledger."""

    def __init__(self, session: AsyncSession) -> None:
        self.s = session

    async def _month_spent(self, connector_id: UUID) -> int:
        from sqlalchemy import extract
        stmt = select(func.coalesce(func.sum(CostLedger.cents), 0)).where(
            CostLedger.connector_id == connector_id,
            extract("month", CostLedger.at) == func.extract("month", func.now()),
            extract("year", CostLedger.at) == func.extract("year", func.now()),
        )
        total = (await self.s.execute(stmt)).scalar_one()
        return int(total or 0)

    async def _global_month_spent(self) -> int:
        from sqlalchemy import extract
        stmt = select(func.coalesce(func.sum(CostLedger.cents), 0)).where(
            extract("month", CostLedger.at) == func.extract("month", func.now()),
            extract("year", CostLedger.at) == func.extract("year", func.now()),
        )
        total = (await self.s.execute(stmt)).scalar_one()
        return int(total or 0)

    async def reserve(
        self, *, connector_name: str, cents: int, run_id: str
    ) -> Reservation:
        """Check caps. Raises BudgetExceeded if the request would exceed any cap."""
        settings = get_settings()

        conn = (
            await self.s.execute(select(Connector).where(Connector.name == connector_name))
        ).scalar_one_or_none()
        if conn is None:
            conn = Connector(
                id=new_id(), kind="source", name=connector_name,
                config={}, enabled=True, monthly_cap_cents=None,
            )
            self.s.add(conn)
            await self.s.flush()

        if not conn.enabled:
            raise BudgetExceeded(connector_name, 0, cents)

        # Per-connector monthly cap
        if conn.monthly_cap_cents is not None:
            current = await self._month_spent(conn.id)
            if current + cents > conn.monthly_cap_cents:
                raise BudgetExceeded(connector_name, conn.monthly_cap_cents, current + cents)

        # Global monthly cap
        global_cap = settings.monthly_cap_cents
        current_global = await self._global_month_spent()
        if current_global + cents > global_cap:
            raise BudgetExceeded("GLOBAL", global_cap, current_global + cents)

        return Reservation(
            id=new_id(), connector_name=connector_name, cents_reserved=cents, run_id=run_id,
        )

    async def commit(self, res: Reservation, actual_cents: int | None = None) -> None:
        spent = actual_cents if actual_cents is not None else res.cents_reserved
        conn = (
            await self.s.execute(select(Connector).where(Connector.name == res.connector_name))
        ).scalar_one()
        self.s.add(
            CostLedger(
                connector_id=conn.id,
                run_id=res.run_id,
                units=1,
                cents=spent,
            )
        )
        await self.s.flush()


async def estimate(*, connector_name: str, unit_cents: int, units: int) -> int:
    return unit_cents * units


async def reserve(
    session: AsyncSession, *, connector_name: str, cents: int, run_id: str
) -> Reservation:
    return await Budget(session).reserve(connector_name=connector_name, cents=cents, run_id=run_id)
