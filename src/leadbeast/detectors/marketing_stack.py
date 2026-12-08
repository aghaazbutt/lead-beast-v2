"""marketing_stack detector — pixels, CMS, email platform, chat, booking, CRM forms.

Dev Spec §9. Fingerprints the page HTML for marketing tools so operator sees
what's already in place.
"""

from __future__ import annotations

import httpx

from leadbeast.core.config import get_settings
from leadbeast.detectors._html import (
    detect_analytics,
    detect_booking,
    detect_chatbot,
    detect_cms,
    detect_newsletter,
)
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class MarketingStack(Detector):
    name = "marketing_stack"
    version = "1"
    produces = ("cms", "pixels", "email_platform", "chat_widget", "booking_widget", "crm_forms")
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
                resp = await client.get(url)
        except httpx.HTTPError as e:
            for sig in self.produces:
                events.append(self.unknown(ctx, sig, f"http_error:{e}"))
            return DetectorResult(events=events)

        html = resp.text
        final = str(resp.url)

        cms = detect_cms(html)
        analytics = detect_analytics(html)
        chat = detect_chatbot(html)
        booking = detect_booking(html)
        email = detect_newsletter(html)
        crm_forms = any(x in html.lower() for x in ("hsforms.net", "hbspt.forms.create", "formstack", "gravityforms"))

        events.append(self.ev(ctx, signal="cms",
                              state="observed_yes" if cms else "not_detected",
                              source="http", source_url=final, value={"cms": cms} if cms else None))
        events.append(self.ev(ctx, signal="pixels",
                              state="observed_yes" if analytics else "not_detected",
                              source="http", source_url=final, value={"tools": analytics} if analytics else None))
        events.append(self.ev(ctx, signal="chat_widget",
                              state="observed_yes" if chat else "not_detected",
                              source="http", source_url=final, value={"tools": chat} if chat else None))
        events.append(self.ev(ctx, signal="booking_widget",
                              state="observed_yes" if booking else "not_detected",
                              source="http", source_url=final, value={"tools": booking} if booking else None))
        events.append(self.ev(ctx, signal="email_platform",
                              state="observed_yes" if email else "not_detected",
                              source="http", source_url=final, value={"tools": email} if email else None))
        events.append(self.ev(ctx, signal="crm_forms",
                              state="observed_yes" if crm_forms else "not_detected",
                              source="http", source_url=final))

        return DetectorResult(events=events)
