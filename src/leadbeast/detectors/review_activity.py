"""review_activity detector — Dev Spec §9.

Review count/velocity from listing payload. In Phase 2 the only input we have is
whatever the source adapter captured (OSM doesn't carry reviews). When review
data arrives from another adapter (BBB, Yelp manual research) this detector
reads it from ctx.raw.

For now: emit `not_detected` when data is absent — honest, not silently false.
"""

from __future__ import annotations

from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class ReviewActivity(Detector):
    name = "review_activity"
    version = "1"
    produces = ("review_count", "review_velocity", "last_review_age")
    needs_render = False
    cost_cents = 0
    window_days = 30

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        raw = ctx.raw
        count = raw.get("review_count")
        velocity = raw.get("review_velocity")  # reviews / month
        last_age_days = raw.get("last_review_age_days")

        events = []
        if isinstance(count, int) and count >= 0:
            events.append(self.ev(ctx, signal="review_count", state="observed_yes",
                                  source=raw.get("review_source", "listing"),
                                  value={"count": count}))
        else:
            events.append(self.ev(ctx, signal="review_count", state="not_detected", source="rule"))

        if isinstance(velocity, (int, float)):
            events.append(self.ev(ctx, signal="review_velocity",
                                  state="observed_yes" if velocity > 0 else "observed_no",
                                  source="listing", value={"per_month": velocity}))
        else:
            events.append(self.ev(ctx, signal="review_velocity", state="not_detected", source="rule"))

        if isinstance(last_age_days, int):
            events.append(self.ev(ctx, signal="last_review_age",
                                  state="observed_yes" if last_age_days < 90 else "observed_no",
                                  source="listing", value={"days": last_age_days}))
        else:
            events.append(self.ev(ctx, signal="last_review_age", state="not_detected", source="rule"))

        return DetectorResult(events=events)
