"""trend_review_pace detector — Dev Spec §19.4.

Looks at the business's own evidence_event history for the `review_count`
or `review_velocity` signal and emits:
- `trend_review_pace: accelerating | steady | stalled | stopped`

Reads from the ledger only; no new source calls. Runs after review_activity
or listing_claimed has populated at least one review_count row.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.clock import now
from leadbeast.core.models import EvidenceEventModel
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class TrendReviewPace(Detector):
    name = "trend_review_pace"
    version = "1"
    produces = ("trend_review_pace",)
    needs_render = False
    cost_cents = 0
    window_days = 180

    # Detectors can read the DB when needed — this one needs ledger history.
    async def run_with_session(
        self, ctx: DetectorContext, session: AsyncSession
    ) -> DetectorResult:
        cutoff = now() - timedelta(days=180)
        rows = (await session.execute(
            select(EvidenceEventModel)
            .where(EvidenceEventModel.business_id == ctx.business_id)
            .where(EvidenceEventModel.signal.in_(["review_count", "review_velocity"]))
            .where(EvidenceEventModel.observed_at >= cutoff)
            .order_by(EvidenceEventModel.observed_at.asc())
        )).scalars().all()

        if len(rows) < 2:
            return DetectorResult(events=[self.unknown(ctx, "trend_review_pace", "not_enough_history")])

        def _count(e: EvidenceEventModel) -> float | None:
            v = e.value if isinstance(e.value, dict) else None
            if not v:
                return None
            for k in ("count", "review_count", "value"):
                if k in v:
                    try:
                        return float(v[k])
                    except (TypeError, ValueError):
                        return None
            return None

        counts = [(r.observed_at, _count(r)) for r in rows]
        counts = [(t, c) for t, c in counts if c is not None]
        if len(counts) < 2:
            return DetectorResult(events=[self.unknown(ctx, "trend_review_pace", "no_numeric_count")])

        first_t, first_c = counts[0]
        last_t, last_c = counts[-1]
        days = max(1.0, (last_t - first_t).total_seconds() / 86400.0)
        delta_per_month = (last_c - first_c) * 30.0 / days

        if last_c == first_c and days > 60:
            state = "stopped"
        elif delta_per_month < 0.2:
            state = "stalled"
        elif delta_per_month < 2.0:
            state = "steady"
        else:
            state = "accelerating"

        return DetectorResult(events=[self.ev(
            ctx, signal="trend_review_pace", state="observed_yes", source="ledger",
            value={
                "state": state,
                "delta_per_month": round(delta_per_month, 2),
                "window_days": int(days),
                "samples": len(counts),
            },
        )])

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        # Fallback when the pipeline runs us without a session — emit unknown.
        return DetectorResult(events=[self.unknown(ctx, "trend_review_pace", "no_session")])
