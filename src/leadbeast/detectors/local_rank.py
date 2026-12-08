"""local_rank detector — Dev Spec §9.

Rank is "sampled evidence" per Feature Doc §15.5 — must be repeated on different
days and never scraped against Google's TOS. In Phase 2 we accept rank inputs
from a research-task payload (manual check) and never scrape Google.

When no rank data exists, we emit `unknown` with a note so the Human Research
Queue picks it up.
"""

from __future__ import annotations

from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class LocalRank(Detector):
    name = "local_rank"
    version = "1"
    produces = ("map_pack_rank", "organic_rank")
    needs_render = False
    cost_cents = 0
    window_days = 30

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        raw = ctx.raw
        mp = raw.get("map_pack_rank")  # None | 1..20
        org = raw.get("organic_rank")

        events = []
        if isinstance(mp, int):
            events.append(self.ev(ctx, signal="map_pack_rank",
                                  state="observed_yes" if mp <= 3 else "observed_no",
                                  source="research_task", value={"rank": mp}))
        else:
            events.append(self.unknown(ctx, "map_pack_rank", "no_research_task_yet"))

        if isinstance(org, int):
            events.append(self.ev(ctx, signal="organic_rank",
                                  state="observed_yes" if org <= 10 else "observed_no",
                                  source="research_task", value={"rank": org}))
        else:
            events.append(self.unknown(ctx, "organic_rank", "no_research_task_yet"))

        return DetectorResult(events=events)
