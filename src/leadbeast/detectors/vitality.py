"""vitality detector — Dev Spec §9 vitality signal family.

Produces open_status, recent_activity, closure_signals from Overpass-derived fields
+ phone connectivity. Fail ends scoring with class D (§15.6 step 1).
"""

from __future__ import annotations

from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class VitalityDetector(Detector):
    name = "vitality"
    version = "1"
    produces = ("open_status", "recent_activity", "closure_signals")
    needs_render = False
    cost_cents = 0
    window_days = 30

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        events = []
        raw = ctx.raw

        # open_status — OSM `opening_hours` tag present ⇒ probably open; explicit `disused`/`abandoned` ⇒ closed.
        osm_tags = raw.get("osm_tags", {}) if isinstance(raw.get("osm_tags"), dict) else {}
        closed_marker = any(k.startswith(("disused:", "abandoned:", "demolished:")) for k in osm_tags)
        hours = osm_tags.get("opening_hours")

        if closed_marker:
            events.append(self.ev(ctx, signal="closure_signals", state="observed_yes",
                                  source="osm", value={"marker": "disused_or_abandoned"}))
            events.append(self.ev(ctx, signal="open_status", state="observed_no", source="osm"))
        elif hours:
            events.append(self.ev(ctx, signal="open_status", state="observed_yes", source="osm",
                                  value={"opening_hours": hours}))
            events.append(self.ev(ctx, signal="closure_signals", state="observed_no", source="osm"))
        else:
            # No negative signal but no proof of open either — not_detected, not unknown.
            events.append(self.ev(ctx, signal="open_status", state="not_detected", source="osm"))

        # recent_activity — phone present or website — basic proof of activity.
        has_phone = bool(ctx.phone_e164)
        has_site = bool(ctx.domain or ctx.website)
        events.append(self.ev(
            ctx,
            signal="recent_activity",
            state="observed_yes" if (has_phone or has_site) else "not_detected",
            source="rule",
            value={"phone": has_phone, "website": has_site},
        ))

        return DetectorResult(events=events)
