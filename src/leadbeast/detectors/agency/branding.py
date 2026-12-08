"""branding_consistency — agency readiness §30, signal #6.

Rough first pass: look for a logo image + favicon. Deep brand consistency
requires cross-channel review (manual); emit `not_detected` when we can't tell.
"""

from __future__ import annotations

import httpx

from leadbeast.core.config import get_settings
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class BrandingConsistency(Detector):
    name = "branding_consistency"
    version = "1"
    produces = ("branding_consistency",)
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

        lowered = resp.text.lower()
        has_logo = any(m in lowered for m in ("logo", "<img src=\"/logo"))
        has_favicon = "rel=\"icon\"" in lowered or "rel=\"shortcut icon\"" in lowered
        strong = has_logo and has_favicon
        return DetectorResult(events=[
            self.ev(ctx, signal="branding_consistency",
                    state="observed_yes" if strong else "observed_no",
                    source="http", source_url=str(resp.url),
                    value={"logo": has_logo, "favicon": has_favicon}, confidence="low")
        ])
