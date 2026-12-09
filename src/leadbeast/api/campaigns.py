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
    """Every campaign with counts of discovered + scored + A/B businesses."""
    campaigns = (
        await session.execute(
            select(Campaign).order_by(Campaign.created_at.desc()).limit(limit)
        )
    ).scalars().all()

    rows: list[CampaignRow] = []
    for c in campaigns:
        # Discovered = source_records linked to a business that was created during this campaign.
        # In v1 we don't persist campaign_id on source_record, so approximate by
        # business created_at overlap with the campaign.
        discovered = (
            await session.execute(
                select(func.count()).select_from(ScoreSnapshot)
                .where(ScoreSnapshot.campaign_id == c.id)
            )
        ).scalar() or 0
        scored_cls = (
            await session.execute(
                select(ScoreSnapshot.cls)
                .where(ScoreSnapshot.campaign_id == c.id)
            )
        ).scalars().all()
        class_a_b = sum(1 for cls in scored_cls if cls in ("A", "B"))
        # Rough discovered count: all businesses that exist, minus previously scored ones.
        # If score_snapshot rows exist for this campaign, use that; otherwise show total DB.
        total_discovered = (
            await session.execute(select(func.count()).select_from(Business))
        ).scalar() or 0
        rows.append(
            CampaignRow(
                id=str(c.id),
                name=c.name,
                area=c.area or "—",
                status=c.status,
                created_at=c.created_at,
                discovered=int(total_discovered if len(scored_cls) == 0 else discovered),
                scored=len(scored_cls),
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
