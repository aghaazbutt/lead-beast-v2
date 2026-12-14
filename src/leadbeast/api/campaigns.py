"""Campaign list + CRUD service functions backing the /campaigns UI."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.models import (
    Business,
    Campaign,
    IdentityLink,
    Offer,
    ScoreSnapshot,
    SourceRecord,
)


@dataclass
class CampaignRow:
    id: str
    name: str
    area: str
    status: str
    created_at: datetime
    discovered: int
    scored: int
    class_a_b: int


async def list_campaigns(session: AsyncSession, *, limit: int = 100) -> list[CampaignRow]:
    """Every campaign with per-campaign counts.

    Discovered = distinct businesses that have a SourceRecord with campaign_id
    (fallback to distinct businesses with a score_snapshot in this campaign,
    for legacy records where SourceRecord.campaign_id wasn't set).
    Scored = distinct businesses with a score_snapshot for this campaign.
    """
    # Hide system catch-all campaigns ("process-all", "on-demand") from the
    # operator-facing list — they're only used internally by the global
    # Process-All and single-business process actions, and their aggregate
    # stats don't correspond to any real campaign scope.
    campaigns = (
        await session.execute(
            select(Campaign)
            .where(Campaign.name.notin_(["process-all", "on-demand"]))
            .order_by(Campaign.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()

    rows: list[CampaignRow] = []
    for c in campaigns:
        scored = int((
            await session.execute(
                select(func.count(func.distinct(ScoreSnapshot.business_id)))
                .where(ScoreSnapshot.campaign_id == c.id)
            )
        ).scalar() or 0)
        scored_cls = (
            await session.execute(
                select(ScoreSnapshot.cls)
                .where(ScoreSnapshot.campaign_id == c.id)
            )
        ).scalars().all()
        class_a_b = sum(1 for cls in scored_cls if cls in ("A", "B"))

        # Discovered = distinct businesses with a SourceRecord stamped with
        # this campaign_id. Falls back to `scored` for legacy rows written
        # before the orchestration fix (where SourceRecord.campaign_id is null).
        discovered = int((
            await session.execute(
                select(func.count(func.distinct(SourceRecord.business_id)))
                .where(SourceRecord.campaign_id == c.id)
                .where(SourceRecord.business_id.isnot(None))
            )
        ).scalar() or 0)
        if discovered == 0:
            discovered = scored

        rows.append(
            CampaignRow(
                id=str(c.id),
                name=c.name,
                area=c.area or "—",
                status=c.status,
                created_at=c.created_at,
                discovered=discovered,
                scored=scored,
                class_a_b=class_a_b,
            )
        )
    return rows


async def unprocessed_count(session: AsyncSession) -> int:
    """How many businesses are discovered but have no score_snapshot yet."""
    return int(
        (await session.execute(
            select(func.count()).select_from(Business)
            .outerjoin(ScoreSnapshot, ScoreSnapshot.business_id == Business.id)
            .where(ScoreSnapshot.id.is_(None))
        )).scalar() or 0
    )


async def unprocessed_business_ids(session: AsyncSession, *, limit: int = 100) -> list[UUID]:
    return list(
        (await session.execute(
            select(Business.id)
            .outerjoin(ScoreSnapshot, ScoreSnapshot.business_id == Business.id)
            .where(ScoreSnapshot.id.is_(None))
            .limit(limit)
        )).scalars().all()
    )


async def delete_campaign(session: AsyncSession, *, campaign_id: UUID) -> bool:
    """Soft delete — mark status 'deleted'. Keeps score_snapshot rows for history."""
    c = await session.get(Campaign, campaign_id)
    if c is None:
        return False
    c.status = "deleted"
    await session.flush()
    return True


# ---- Full CRUD -------------------------------------------------------------

async def campaign_detail(
    session: AsyncSession, *, campaign_id: UUID
) -> dict | None:
    """Full campaign view: editable fields, counts, top scored businesses."""
    c = await session.get(Campaign, campaign_id)
    if c is None:
        return None
    offer = await session.get(Offer, c.offer_id) if c.offer_id else None

    snaps = (await session.execute(
        select(ScoreSnapshot).where(ScoreSnapshot.campaign_id == c.id)
        .order_by(ScoreSnapshot.total.desc()).limit(50)
    )).scalars().all()
    class_counts: dict[str, int] = {}
    for sn in snaps:
        class_counts[sn.cls] = class_counts.get(sn.cls, 0) + 1

    top: list[dict] = []
    for sn in snaps[:20]:
        biz = await session.get(Business, sn.business_id)
        top.append({
            "business_id": str(sn.business_id),
            "name": biz.canonical_name if biz else "—",
            "trade": biz.trade if biz else None,
            "cls": sn.cls,
            "total": float(sn.total),
            "confidence": sn.confidence,
        })

    # Discovered-but-not-scored-in-this-campaign — the number for the
    # "Process all N" button on the detail page
    scored_bids = {sn.business_id for sn in snaps}
    discovered_bids = set((await session.execute(
        select(SourceRecord.business_id).where(
            SourceRecord.campaign_id == c.id,
            SourceRecord.business_id.isnot(None),
        ).distinct()
    )).scalars().all())
    waiting = len(discovered_bids - scored_bids)

    return {
        "id": str(c.id),
        "name": c.name,
        "area": c.area,
        "status": c.status,
        "size_min": c.size_min,
        "size_max": c.size_max,
        "budget_cap_cents": c.budget_cap_cents,
        "score_threshold": c.score_threshold,
        "offer_name": offer.name if offer else "—",
        "created_at": c.created_at,
        "updated_at": c.updated_at,
        "scored": len(snaps),
        "class_counts": class_counts,
        "top": top,
        "discovered": len(discovered_bids),
        "waiting": waiting,
    }


async def update_campaign(
    session: AsyncSession, *,
    campaign_id: UUID,
    name: str | None = None,
    area: str | None = None,
    size_min: int | None = None,
    size_max: int | None = None,
    score_threshold: int | None = None,
    budget_cap_cents: int | None = None,
) -> bool:
    c = await session.get(Campaign, campaign_id)
    if c is None:
        return False
    if name is not None and name.strip():
        c.name = name.strip()
    if area is not None and area.strip():
        c.area = area.strip()
    if size_min is not None:
        c.size_min = max(1, int(size_min))
    if size_max is not None:
        c.size_max = max(c.size_min, int(size_max))
    if score_threshold is not None:
        c.score_threshold = max(0, min(100, int(score_threshold)))
    if budget_cap_cents is not None:
        c.budget_cap_cents = max(0, int(budget_cap_cents))
    await session.flush()
    return True


async def set_campaign_status(
    session: AsyncSession, *, campaign_id: UUID, status: str
) -> bool:
    allowed = {"draft", "discovering", "discovered", "running", "paused", "completed", "deleted"}
    if status not in allowed:
        return False
    c = await session.get(Campaign, campaign_id)
    if c is None:
        return False
    c.status = status
    await session.flush()
    return True
