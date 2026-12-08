"""mobile_friendly — agency readiness §30, signal #13 (broader than speed-only)."""

from __future__ import annotations

import httpx

from leadbeast.core.config import get_settings
from leadbeast.detectors._html import meta_viewport_mobile_friendly
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class MobileFriendly(Detector):
    name = "agency_mobile_friendly"
    version = "1"
    produces = ("agency_mobile_friendly",)
    needs_render = False
    cost_cents = 0
    window_days = 90

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        url = ctx.website or (f"https://{ctx.domain}" if ctx.domain else None)
        if not url:
            return DetectorResult(events=[self.unknown(ctx, self.name, "no_url")])
        try:
            async with httpx.AsyncClient(
                timeout=15.0, headers={"User-Agent": get_settings().user_agent},
                follow_redirects=True,
            ) as client:
                resp = await client.get(url)
        except httpx.HTTPError as e:
            return DetectorResult(events=[self.unknown(ctx, self.name, f"http:{e}")])

        mobile = meta_viewport_mobile_friendly(resp.text)
        return DetectorResult(events=[
            self.ev(ctx, signal="agency_mobile_friendly",
                    state="observed_yes" if mobile else "observed_no",
                    source="http", source_url=str(resp.url))
        ])
