"""geo_visibility detector — Dev Spec §29.

Reads whether a Google AI Overview panel appeared for the business's trade+city
and whether the business's name was mentioned. In Phase 2 we read from
ctx.raw["serp"] which is populated by the manual search research task (S11).
No crawling of Google here — compliance with S47.
"""

from __future__ import annotations

from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class GeoVisibility(Detector):
    name = "geo_visibility"
    version = "1"
    produces = ("geo_visibility",)
    needs_render = False
    cost_cents = 0
    window_days = 30

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        serp = ctx.raw.get("serp") or {}
        overview_shown = serp.get("ai_overview_shown")
        if overview_shown is None:
            return DetectorResult(events=[self.unknown(ctx, "geo_visibility", "no_serp_data")])
        mentioned = ctx.name.lower() in (serp.get("ai_overview_text") or "").lower()
        return DetectorResult(
            events=[
                self.ev(
                    ctx,
                    signal="geo_visibility",
                    state="observed_yes" if mentioned else "observed_no",
                    source="research_task",
                    source_url=serp.get("search_url"),
                    value={"overview_shown": overview_shown, "mentioned": mentioned,
                           "query": serp.get("query")},
                )
            ]
        )
