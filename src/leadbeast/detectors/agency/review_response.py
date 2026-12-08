"""review_response_rate — agency readiness §30, signal #5.

Reads from ctx.raw["review_responses"] (manual researcher data). No scraping of
review platforms.
"""

from __future__ import annotations

from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class ReviewResponseRate(Detector):
    name = "review_response_rate"
    version = "1"
    produces = ("review_response_rate",)
    needs_render = False
    cost_cents = 0
    window_days = 90

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        rr = ctx.raw.get("review_responses")
        if rr is None:
            return DetectorResult(events=[self.unknown(ctx, self.name, "no_research_data")])
        rate = rr.get("rate") if isinstance(rr, dict) else None
        if not isinstance(rate, (int, float)):
            return DetectorResult(events=[self.unknown(ctx, self.name, "invalid_rate")])
        gap = rate < 0.3
        return DetectorResult(events=[
            self.ev(ctx, signal="review_response_rate",
                    state="observed_yes" if gap else "observed_no",
                    source="research_task",
                    value={"rate": rate})
        ])
