"""Panic Alert evaluator — Dev Spec §20.4.

For every active watch, snapshot all matching businesses and persist a
panic_alert row per new match (UNIQUE watch_id + dedupe_key stops duplicates).
Then fire the configured notifier chain.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.alerts.card import build_card
from leadbeast.alerts.matcher import BusinessState, WatchRule, decide, dedupe_key
from leadbeast.alerts.notifiers import InAppNotifier, NtfyNotifier, TelegramNotifier
from leadbeast.alerts.notifiers.base import Notifier, deliver
from leadbeast.core.clock import now
from leadbeast.core.config import get_settings
from leadbeast.core.ids import new_id
from leadbeast.core.logging import get_logger
from leadbeast.core.models import (
    Business,
    GateResultModel,
    PanicAlert,
    PanicWatch,
    ScoreSnapshot,
)

logger = get_logger(__name__)


def _rule_from_row(row: PanicWatch) -> WatchRule:
    r = row.rule or {}
    return WatchRule(
        industries=r.get("industries", []),
        areas=r.get("areas", []),
        aspects=r.get("aspects", []),
        problems=r.get("problems", []),
        technology=r.get("technology", []),
        min_pressure=int(r.get("min_pressure", 60)),
        rising_only=bool(r.get("rising_only", True)),
        min_class=r.get("min_class", "B"),
    )


def _cooldown_bucket(cooldown_days: int, ts: datetime | None = None) -> int:
    ts = ts or now()
    secs = int(ts.timestamp())
    days = cooldown_days or 7
    return secs // (days * 86400)


async def _business_snapshots(session: AsyncSession) -> list[BusinessState]:
    """Latest score_snapshot per business → BusinessState for the matcher."""
    stmt = text(
        """
        SELECT DISTINCT ON (b.id)
            b.id, b.canonical_name, b.trade, b.address, b.status,
            s.cls, s.total, s.coverage
        FROM business b
        LEFT JOIN score_snapshot s ON s.business_id = b.id
        ORDER BY b.id, s.created_at DESC
        """
    )
    rows = (await session.execute(stmt)).mappings().all()

    # Gate pass check — look up latest gate_result for each business.
    out: list[BusinessState] = []
    for r in rows:
        if r["cls"] is None:
            continue
        # Pull gates for the latest snapshot
        gates = (
            await session.execute(
                select(GateResultModel)
                .join(ScoreSnapshot, ScoreSnapshot.id == GateResultModel.snapshot_id)
                .where(ScoreSnapshot.business_id == r["id"])
                .order_by(ScoreSnapshot.created_at.desc())
                .limit(10)
            )
        ).scalars().all()
        vitality_pass = next((g.passed for g in gates if g.gate == "vitality"), True)
        can_pay = True
        area = None
        if isinstance(r["address"], dict):
            city = r["address"].get("city")
            state = r["address"].get("state")
            if city and state:
                area = f"{city}, {state}"
        out.append(
            BusinessState(
                business_id=str(r["id"]),
                trade=r["trade"],
                area=area,
                priority_class=r["cls"],
                pressure_index=float(r["total"] or 0),  # for v1, reuse total as pressure
                pressure_direction="rising",
                vitality_pass=vitality_pass,
                can_pay=can_pay,
                top_aspect="leads_leaking",  # v1 default aspect
            )
        )
    return out


def _default_notifiers() -> list[Notifier]:
    """Priority order: in-app always, then ntfy, then telegram."""
    notifiers: list[Notifier] = [InAppNotifier()]
    s = get_settings()
    if s.ntfy_url:
        notifiers.append(NtfyNotifier())
    if s.telegram_bot_token.get_secret_value() and s.telegram_chat_id:
        notifiers.append(TelegramNotifier())
    return notifiers


async def evaluate_all_watches(session: AsyncSession) -> dict[str, int]:
    """Walk every enabled watch against the current snapshot set.

    Returns {'alerts_created': N, 'deliveries_ok': M, 'deliveries_failed': K}.
    """
    watches = (
        await session.execute(select(PanicWatch).where(PanicWatch.enabled.is_(True)))
    ).scalars().all()
    if not watches:
        return {"alerts_created": 0, "deliveries_ok": 0, "deliveries_failed": 0}

    snapshots = await _business_snapshots(session)
    notifiers = _default_notifiers()

    created = 0
    ok_count = 0
    fail_count = 0

    for watch in watches:
        rule = _rule_from_row(watch)
        for biz in snapshots:
            decision = decide(biz=biz, rule=rule)
            if not decision.matched:
                continue

            bucket = _cooldown_bucket(watch.cooldown_days)
            key = dedupe_key(
                business_id=biz.business_id,
                aspect=decision.aspect or "any",
                event=decision.event or "new_match",
                cooldown_bucket=bucket,
            )

            # UPSERT via ON CONFLICT
            res = await session.execute(
                text(
                    """
                    INSERT INTO panic_alert (id, watch_id, business_id, event, aspect,
                                              pressure, direction, evidence_ids,
                                              dedupe_key, unverified, status, created_at)
                    VALUES (:id, :wid, :bid, :event, :aspect, :pressure, :direction,
                            ARRAY[]::uuid[], :dedupe, :unverified, 'pending', NOW())
                    ON CONFLICT (watch_id, dedupe_key) DO NOTHING
                    RETURNING id
                    """
                ).bindparams(
                    id=new_id(), wid=watch.id, bid=UUID(biz.business_id),
                    event=decision.event or "new_match",
                    aspect=decision.aspect or "any",
                    pressure=int(biz.pressure_index),
                    direction=biz.pressure_direction,
                    dedupe=key, unverified=decision.unverified,
                )
            )
            inserted = res.scalar_one_or_none()
            if inserted is None:
                continue  # dedupe hit

            created += 1
            card = build_card(
                business_name=biz.business_id,  # name resolution would go here in v2
                trade=biz.trade,
                area=biz.area,
                aspect=decision.aspect or "leads_leaking",
                pressure=int(biz.pressure_index),
                direction=biz.pressure_direction,
                klass=biz.priority_class or "B",
                evidence_count=0,
                confidence="medium",
                detected_at=now(),
                url=f"/business/{biz.business_id}",
            )
            results = await deliver(card, notifiers)
            ok_count += sum(1 for r in results if r.ok)
            fail_count += sum(1 for r in results if not r.ok)

    await session.flush()
    logger.info("evaluate_watches", alerts=created, ok=ok_count, failed=fail_count)
    return {"alerts_created": created, "deliveries_ok": ok_count, "deliveries_failed": fail_count}
