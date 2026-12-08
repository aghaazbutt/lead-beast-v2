"""Service functions behind the UI screens (Dev Spec §14).

OpportunityQuery, BusinessView, CampaignService, MarketService, etc. — thin
wrappers over SQL that the Jinja templates call via the FastAPI routes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.models import (
    Audit,
    Business,
    EvidenceEventModel,
    GateResultModel,
    ScoreSnapshot,
)


@dataclass
class OpportunityRow:
    business_id: UUID
    name: str
    trade: str | None
    size_band: str
    cls: str
    total: float
    gap_summary: str
    status: str


async def opportunity_rows(session: AsyncSession, *, limit: int = 100) -> list[OpportunityRow]:
    """Latest score_snapshot per business, sorted by total DESC."""
    subq = (
        select(
            ScoreSnapshot.business_id,
            func.max(ScoreSnapshot.created_at).label("latest_at"),
        )
        .group_by(ScoreSnapshot.business_id)
        .subquery()
    )
    stmt = (
        select(ScoreSnapshot, Business)
        .join(subq, (ScoreSnapshot.business_id == subq.c.business_id)
                   & (ScoreSnapshot.created_at == subq.c.latest_at))
        .join(Business, Business.id == ScoreSnapshot.business_id)
        .order_by(ScoreSnapshot.total.desc())
        .limit(limit)
    )
    rows: list[OpportunityRow] = []
    for snap, biz in (await session.execute(stmt)).all():
        gap_summary = ", ".join(snap.gap_types or []) or "—"
        rows.append(
            OpportunityRow(
                business_id=biz.id,
                name=biz.canonical_name,
                trade=biz.trade,
                size_band=biz.size_band,
                cls=snap.cls,
                total=float(snap.total),
                gap_summary=gap_summary,
                status=biz.status,
            )
        )
    return rows


async def opportunity_stats(session: AsyncSession) -> dict[str, int]:
    """Headline numbers for the Opportunities page stat cards."""
    total_biz = (await session.execute(select(func.count()).select_from(Business))).scalar() or 0
    scored = (await session.execute(select(func.count(func.distinct(ScoreSnapshot.business_id))))).scalar() or 0
    # Latest snapshot per business, then count A + B
    cls_subq = (
        select(
            ScoreSnapshot.business_id,
            func.max(ScoreSnapshot.created_at).label("latest_at"),
        ).group_by(ScoreSnapshot.business_id).subquery()
    )
    top = (await session.execute(
        select(ScoreSnapshot.cls)
        .join(cls_subq, (ScoreSnapshot.business_id == cls_subq.c.business_id)
                       & (ScoreSnapshot.created_at == cls_subq.c.latest_at))
    )).scalars().all()
    classA = sum(1 for c in top if c == "A")
    classB = sum(1 for c in top if c == "B")
    return {
        "businesses": total_biz,
        "scored": scored,
        "class_a_b": classA + classB,
    }


@dataclass
class EvidenceRow:
    signal: str
    state: str
    source: str
    source_url: str | None
    age_days: int
    confidence: str


async def business_360(session: AsyncSession, *, business_id: UUID) -> dict[str, Any]:
    """Full Business 360 payload: business, latest score, gates, evidence rows."""
    biz = await session.get(Business, business_id)
    if biz is None:
        return {}

    snap = (
        await session.execute(
            select(ScoreSnapshot)
            .where(ScoreSnapshot.business_id == business_id)
            .order_by(ScoreSnapshot.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    gates: list[GateResultModel] = []
    if snap is not None:
        gates = (
            await session.execute(
                select(GateResultModel).where(GateResultModel.snapshot_id == snap.id)
            )
        ).scalars().all()

    evidence_rows: list[EvidenceRow] = []
    now = (await session.execute(func.statement_timestamp().select())).scalar()
    for ev in (
        await session.execute(
            select(EvidenceEventModel)
            .where(EvidenceEventModel.business_id == business_id)
            .order_by(EvidenceEventModel.observed_at.desc())
        )
    ).scalars():
        age = (now - ev.observed_at).days if now else 0
        evidence_rows.append(
            EvidenceRow(
                signal=ev.signal,
                state=ev.state,
                source=ev.source,
                source_url=ev.source_url,
                age_days=age,
                confidence=ev.confidence,
            )
        )

    audit = (
        await session.execute(
            select(Audit)
            .where(Audit.business_id == business_id)
            .order_by(Audit.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    return {
        "business": biz,
        "snapshot": snap,
        "gates": gates,
        "evidence": evidence_rows,
        "audit": audit,
    }
