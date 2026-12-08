"""ssl_present — agency readiness §30, signal #12."""

from __future__ import annotations

import httpx

from leadbeast.core.config import get_settings
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class SSLPresent(Detector):
    name = "ssl_present"
    version = "1"
    produces = ("ssl_present",)
    needs_render = False
    cost_cents = 0
    window_days = 90

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        url = ctx.website or (f"https://{ctx.domain}" if ctx.domain else None)
        if not url:
            return DetectorResult(events=[self.unknown(ctx, self.name, "no_url")])
        try:
            async with httpx.AsyncClient(
                timeout=10.0, headers={"User-Agent": get_settings().user_agent},
                follow_redirects=True,
            ) as client:
                resp = await client.get(url)
        except httpx.HTTPError as e:
            return DetectorResult(events=[self.unknown(ctx, self.name, f"http:{e}")])

        is_https = str(resp.url).startswith("https://")
        return DetectorResult(events=[
            self.ev(ctx, signal="ssl_present",
                    state="observed_yes" if is_https else "observed_no",
                    source="http", source_url=str(resp.url))
        ])
