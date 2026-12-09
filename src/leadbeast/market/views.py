"""Market + learning aggregates.

Backs the Market and learning screen — funnel, gap-by-class mix, signal
precision from golden_label.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.models import (
    Business,
    EvidenceEventModel,
    GoldenLabel,
    ScoreSnapshot,
    SourceRecord,
)


@dataclass
class MarketStats:
    source_records: int = 0
    businesses: int = 0
    scored: int = 0
    class_mix: dict[str, int] = field(default_factory=dict)
    gap_mix: dict[str, int] = field(default_factory=dict)


async def market_stats(session: AsyncSession) -> MarketStats:
    source_records = (await session.execute(select(func.count()).select_from(SourceRecord))).scalar() or 0
    businesses = (await session.execute(select(func.count()).select_from(Business))).scalar() or 0

    latest = (
        select(ScoreSnapshot.business_id, func.max(ScoreSnapshot.created_at).label("latest_at"))
        .group_by(ScoreSnapshot.business_id).subquery()
    )
    snaps = (await session.execute(
        select(ScoreSnapshot.cls, ScoreSnapshot.gap_types)
        .join(latest, (ScoreSnapshot.business_id == latest.c.business_id)
                     & (ScoreSnapshot.created_at == latest.c.latest_at))
    )).all()

    class_mix: dict[str, int] = {"A": 0, "B": 0, "C": 0, "D": 0, "review": 0}
    gap_mix: dict[str, int] = {}
    for cls, gaps in snaps:
        class_mix[cls] = class_mix.get(cls, 0) + 1
        for g in (gaps or []):
            gap_mix[g] = gap_mix.get(g, 0) + 1

    return MarketStats(
        source_records=int(source_records),
        businesses=int(businesses),
        scored=len(snaps),
        class_mix=class_mix,
        gap_mix=gap_mix,
    )


@dataclass
class SignalPrecision:
    signal: str
    precision: float
    n: int
    status: str  # "Live" if >=0.9 else "Held back"


async def signal_precision(session: AsyncSession) -> list[SignalPrecision]:
    """Compare each signal's latest evidence state to the golden truth label."""
    stmt = (
        select(
            EvidenceEventModel.signal,
            EvidenceEventModel.state,
            GoldenLabel.truth,
        )
        .join(
            GoldenLabel,
            (GoldenLabel.business_id == EvidenceEventModel.business_id)
            & (GoldenLabel.signal == EvidenceEventModel.signal),
        )
    )
    rows = (await session.execute(stmt)).all()
    per_signal: dict[str, list[tuple[str, str]]] = {}
    for signal, state, truth in rows:
        per_signal.setdefault(signal, []).append((state, truth))

    out: list[SignalPrecision] = []
    for signal, pairs in sorted(per_signal.items()):
        if not pairs:
            continue
        correct = sum(1 for s, t in pairs if s == t)
        p = correct / len(pairs)
        out.append(
            SignalPrecision(
                signal=signal, precision=round(p, 2), n=len(pairs),
                status="Live" if p >= 0.9 else "Held back",
            )
        )
    return out
