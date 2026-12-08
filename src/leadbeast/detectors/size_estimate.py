"""size_estimate detector — Dev Spec §9.

Estimates size_band (1_to_5 / 6_to_25 / 26_to_150 / 151_plus / unknown) from:
- team page headcount hints (if site crawled)
- OSM tagging (e.g. amenity + building shape)
- registry filings
- review volume

In Phase 2 we only use the inputs that arrive on `ctx.raw` from the discovery
pipeline (OSM tags). PageSpeed/registry inputs land in later phases.
"""

from __future__ import annotations

from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class SizeEstimate(Detector):
    name = "size_estimate"
    version = "1"
    produces = ("size_band", "size_source")
    needs_render = False
    cost_cents = 0
    window_days = 365

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        raw = ctx.raw
        # OSM rarely gives headcount. Fall back to review_count if present.
        reviews = raw.get("review_count")
        if isinstance(reviews, int) and reviews > 0:
            if reviews < 25:
                band = "1_to_5"
            elif reviews < 150:
                band = "6_to_25"
            elif reviews < 500:
                band = "26_to_150"
            else:
                band = "151_plus"
            return DetectorResult(
                events=[
                    self.ev(ctx, signal="size_band", state="inferred", source="ai:rule",
                            span=f"review_count={reviews}",
                            value={"band": band}, confidence="low"),
                    self.ev(ctx, signal="size_source", state="observed_yes", source="rule",
                            value={"source": "review_count"}),
                ]
            )

        return DetectorResult(
            events=[
                self.ev(ctx, signal="size_band", state="unknown", source="rule", confidence="low"),
                self.ev(ctx, signal="size_source", state="not_detected", source="rule"),
            ]
        )
