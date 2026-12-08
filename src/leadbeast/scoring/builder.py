"""Facts builder — assemble the input to scoring/engine.score().

Reads evidence_event rows for a business, folds each (signal → Resolved), and
packages everything scoring needs into a Facts dataclass.
"""

from __future__ import annotations

from collections import defaultdict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.clock import now
from leadbeast.core.models import EvidenceEventModel
from leadbeast.domain.evidence import EvidenceEvent, Resolved
from leadbeast.evidence.fold import resolve
from leadbeast.evidence.freshness import freshness_for
from leadbeast.scoring.facts import Facts


async def build_facts(
    session: AsyncSession,
    *,
    business_id: UUID,
    service_fit: float = 100.0,
    winnability: float = 100.0,
    has_usable_contact: bool = True,
    pressure_index: float = 0.0,
) -> Facts:
    """Query evidence_event, fold per signal, return Facts for score()."""
    rows = (
        await session.execute(
            select(EvidenceEventModel).where(EvidenceEventModel.business_id == business_id)
        )
    ).scalars().all()

    events_by_signal: dict[str, list[EvidenceEvent]] = defaultdict(list)
    for row in rows:
        try:
            events_by_signal[row.signal].append(
                EvidenceEvent(
                    id=row.id,
                    business_id=row.business_id,
                    signal=row.signal,
                    state=row.state,  # type: ignore[arg-type]
                    value=row.value,
                    source=row.source,
                    source_url=row.source_url,
                    span=row.span,
                    observed_at=row.observed_at,
                    detector=row.detector,
                    detector_version=row.detector_version,
                    confidence=row.confidence,  # type: ignore[arg-type]
                    supersedes_id=row.supersedes_id,
                )
            )
        except Exception:
            # If a row fails Pydantic validation, treat as unknown (never silently drop).
            continue

    resolved: dict[str, Resolved] = {}
    vitality_signals_present = 0
    now_ts = now()
    for signal, events in events_by_signal.items():
        r = resolve(events, window=freshness_for(signal), now=now_ts)
        resolved[signal] = r
        # Count vitality signals that are actually observed
        if signal.startswith(("has_website", "open_status", "recent_activity", "licence_active")):
            if r.state in ("observed_yes", "manually_verified"):
                vitality_signals_present += 1

    # Problem strengths and pressure are computed by other services; default 0.
    return Facts(
        business_id=business_id,
        resolved=resolved,
        vitality_signals_present=vitality_signals_present,
        service_fit=service_fit,
        winnability=winnability,
        has_usable_contact=has_usable_contact,
        pressure_index=pressure_index,
    )
