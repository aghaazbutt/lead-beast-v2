"""platform_age — agency readiness §30, signal #11 (legacy CMS detection)."""

from __future__ import annotations

import httpx

from leadbeast.core.config import get_settings
from leadbeast.detectors._html import detect_cms
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector

_LEGACY = {"wordpress", "godaddy"}  # flag broadly; real version check needs HTTP headers


@detector
class PlatformAge(Detector):
    name = "platform_age"
    version = "1"
    produces = ("platform_age",)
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

        cms = detect_cms(resp.text)
        legacy = cms in _LEGACY
        return DetectorResult(events=[
            self.ev(ctx, signal="platform_age",
                    state="observed_yes" if legacy else "observed_no",
                    source="http", source_url=str(resp.url),
                    value={"cms": cms} if cms else None, confidence="low")
        ])
