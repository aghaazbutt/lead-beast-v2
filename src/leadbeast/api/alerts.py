"""Alerts page + watch CRUD."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.models import Business, NotificationChannel, PanicAlert, PanicWatch


async def alerts_page_data(session: AsyncSession) -> dict[str, Any]:
    """Return the data the /alerts page needs."""
    # Headline counts
    active_watches = (await session.execute(
        select(func.count()).select_from(PanicWatch).where(PanicWatch.enabled.is_(True))
    )).scalar() or 0
    paused_watches = (await session.execute(
        select(func.count()).select_from(PanicWatch).where(PanicWatch.enabled.is_(False))
    )).scalar() or 0

    today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    alerts_today = (await session.execute(
        select(func.count()).select_from(PanicAlert)
        .where(PanicAlert.created_at >= today_start)
    )).scalar() or 0
    awaiting = (await session.execute(
        select(func.count()).select_from(PanicAlert)
        .where(PanicAlert.status.in_(["pending", "held"]))
    )).scalar() or 0

    # Inbox: latest 30 alerts joined to business
    inbox_rows = (await session.execute(
        select(PanicAlert, Business)
        .join(Business, Business.id == PanicAlert.business_id)
        .order_by(PanicAlert.created_at.desc())
        .limit(30)
    )).all()
    inbox = [
        {
            "id": str(a.id),
            "business_id": str(a.business_id),
            "business_name": b.canonical_name,
            "area": _area(b.address),
            "line": _line_for_aspect(a.aspect),
            "pressure": a.pressure,
            "direction": a.direction,
            "status": a.status,
            "created_at": a.created_at,
        }
        for a, b in inbox_rows
    ]

    # Watch list
    watches = (await session.execute(
        select(PanicWatch).order_by(PanicWatch.created_at.desc())
    )).scalars().all()
    watch_rows = [
        {
            "id": str(w.id),
            "name": w.name,
            "enabled": w.enabled,
            "rule": w.rule or {},
            "cap_per_day": w.cap_per_day,
            "quiet_start": w.quiet_start, "quiet_end": w.quiet_end,
        }
        for w in watches
    ]

    # Channel health
    channels = (await session.execute(select(NotificationChannel))).scalars().all()
    channel_rows = [{"kind": c.kind, "label": c.label, "healthy": c.healthy} for c in channels]

    return {
        "active_watches": active_watches,
        "paused_watches": paused_watches,
        "alerts_today": alerts_today,
        "awaiting": awaiting,
        "inbox": inbox,
        "watches": watch_rows,
        "channels": channel_rows,
    }


_ASPECT_PHRASES = {
    "leads_leaking": "Time-sensitive: enquiries appear to have slowed",
    "delivery_stuck": "Time-sensitive: delivery appears to be stuck",
    "asking_for_help": "Time-sensitive: public request for help",
    "capacity_pressure": "Time-sensitive: hiring reposted",
    "technical_breakage": "Time-sensitive: site or domain issue",
    "reputation_shock": "Time-sensitive: sudden review change",
}


def _line_for_aspect(aspect: str) -> str:
    return _ASPECT_PHRASES.get(aspect, f"Time-sensitive: {aspect.replace('_', ' ')}")


def _area(address: Any) -> str | None:
    if not isinstance(address, dict):
        return None
    city = address.get("city")
    state = address.get("state")
    if city and state:
        return f"{city}, {state}"
    return city or state


async def create_watch(
    session: AsyncSession,
    *,
    name: str,
    industries: list[str],
    areas: list[str],
    aspects: list[str],
    min_pressure: int = 60,
    rising_only: bool = True,
    min_class: str = "B",
) -> PanicWatch:
    w = PanicWatch(
        name=name,
        enabled=True,
        rule={
            "industries": industries,
            "areas": areas,
            "aspects": aspects,
            "min_pressure": min_pressure,
            "rising_only": rising_only,
            "min_class": min_class,
        },
        style="instant",
        tz="Asia/Karachi",
    )
    session.add(w)
    await session.flush()
    return w


async def toggle_watch(session: AsyncSession, *, watch_id: UUID, enabled: bool) -> bool:
    w = await session.get(PanicWatch, watch_id)
    if w is None:
        return False
    w.enabled = enabled
    await session.flush()
    return True
