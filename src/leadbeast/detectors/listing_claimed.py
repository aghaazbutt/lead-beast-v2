"""listing_claimed detector — Dev Spec §9.

In Phase 2 we cannot read the GBP listing itself (that's S45/S46 post-sale).
We use a public-page proxy: is the business reachable (phone, website) with
hours declared? If the business supplies none of those, the map listing is
likely unclaimed — emit `observed_no` with low confidence rather than silently
unknown.
"""

from __future__ import annotations

from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class ListingClaimed(Detector):
    name = "listing_claimed"
    version = "1"
    produces = ("listing_claimed", "hours_present")
    needs_render = False
    cost_cents = 0
    window_days = 30

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        osm = ctx.raw.get("osm_tags", {}) if isinstance(ctx.raw.get("osm_tags"), dict) else {}
        has_hours = bool(osm.get("opening_hours"))
        has_phone = bool(ctx.phone_e164)
        has_website = bool(ctx.domain or ctx.website)

        # Proxy signal only — real check belongs to A08 GBP Visibility Research.
        claimed = has_hours and (has_phone or has_website)
        return DetectorResult(
            events=[
                self.ev(
                    ctx,
                    signal="listing_claimed",
                    state="observed_yes" if claimed else "observed_no",
                    source="rule",
                    confidence="low",
                    value={"proxy_inputs": {"hours": has_hours, "phone": has_phone, "website": has_website}},
                ),
                self.ev(
                    ctx,
                    signal="hours_present",
                    state="observed_yes" if has_hours else "observed_no",
                    source="osm",
                ),
            ]
        )
