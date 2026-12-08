"""email_capture_present — agency readiness §30, signal #3."""

from __future__ import annotations

import re

import httpx

from leadbeast.core.config import get_settings
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector

_PATTERN = re.compile(r"newsletter|subscribe|mailchimp|klaviyo|constant\s?contact", re.IGNORECASE)


@detector
class EmailCapturePresent(Detector):
    name = "email_capture_present"
    version = "1"
    produces = ("email_capture_present",)
    needs_render = False
    cost_cents = 0
    window_days = 90

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        url = ctx.website or (f"https://{ctx.domain}" if ctx.domain else None)
        if not url:
            return DetectorResult(events=[self.unknown(ctx, "email_capture_present", "no_url")])
        try:
            async with httpx.AsyncClient(
                timeout=15.0, headers={"User-Agent": get_settings().user_agent},
                follow_redirects=True,
            ) as client:
                resp = await client.get(url)
        except httpx.HTTPError as e:
            return DetectorResult(events=[self.unknown(ctx, "email_capture_present", f"http:{e}")])

        found = bool(_PATTERN.search(resp.text))
        return DetectorResult(events=[
            self.ev(ctx, signal="email_capture_present",
                    state="observed_yes" if found else "observed_no",
                    source="http", source_url=str(resp.url))
        ])
