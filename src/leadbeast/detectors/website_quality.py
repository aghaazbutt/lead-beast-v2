"""website_quality detector — mobile-friendly, HTTPS, contact path, booking + call capture.

Dev Spec §9.
"""

from __future__ import annotations

import httpx

from leadbeast.core.config import get_settings
from leadbeast.detectors._html import (
    contact_path_present,
    detect_booking,
    detect_chatbot,
    meta_viewport_mobile_friendly,
)
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class WebsiteQuality(Detector):
    name = "website_quality"
    version = "1"
    produces = (
        "mobile_friendly",
        "https",
        "contact_path",
        "booking_or_call_capture",
        "load_time",
    )
    needs_render = False
    cost_cents = 0
    window_days = 90

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        events = []
        url = ctx.website or (f"https://{ctx.domain}" if ctx.domain else None)
        if not url:
            for sig in self.produces:
                events.append(self.unknown(ctx, sig, "no_url"))
            return DetectorResult(events=events)

        try:
            async with httpx.AsyncClient(
                timeout=20.0,
                headers={"User-Agent": get_settings().user_agent},
                follow_redirects=True,
            ) as client:
                import time
                t0 = time.perf_counter()
                resp = await client.get(url)
                elapsed_ms = int((time.perf_counter() - t0) * 1000)
        except httpx.HTTPError as e:
            for sig in self.produces:
                events.append(self.unknown(ctx, sig, f"http_error:{e}"))
            return DetectorResult(events=events)

        html = resp.text
        final_url = str(resp.url)
        is_https = final_url.startswith("https://")
        mobile = meta_viewport_mobile_friendly(html)
        has_contact = contact_path_present(html)
        has_booking_or_phone = bool(detect_booking(html)) or bool(detect_chatbot(html)) or "tel:" in html.lower()

        events.append(self.ev(ctx, signal="https",
                              state="observed_yes" if is_https else "observed_no",
                              source="http", source_url=final_url))
        events.append(self.ev(ctx, signal="mobile_friendly",
                              state="observed_yes" if mobile else "observed_no",
                              source="http", source_url=final_url))
        events.append(self.ev(ctx, signal="contact_path",
                              state="observed_yes" if has_contact else "observed_no",
                              source="http", source_url=final_url))
        events.append(self.ev(ctx, signal="booking_or_call_capture",
                              state="observed_yes" if has_booking_or_phone else "observed_no",
                              source="http", source_url=final_url))
        events.append(self.ev(ctx, signal="load_time", state="observed_yes",
                              source="http", source_url=final_url,
                              value={"elapsed_ms": elapsed_ms}))

        return DetectorResult(events=events)
