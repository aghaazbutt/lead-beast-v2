"""website_presence detector — Dev Spec §9.

Signals produced:
  has_website, domain_alive, parked

Checks DNS/HTTP on the business's domain. Parked pages are detected via common
parking placeholders or missing <title>.
"""

from __future__ import annotations

import socket

import httpx

from leadbeast.core.config import get_settings
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector

_PARKED_MARKERS = [
    "domain is for sale",
    "buy this domain",
    "this domain may be for sale",
    "default web site page",
    "parked by",
    "is parked free, courtesy of",
    "godaddy.com/forsale",
]


@detector
class WebsitePresence(Detector):
    name = "website_presence"
    version = "1"
    produces = ("has_website", "domain_alive", "parked")
    needs_render = False
    cost_cents = 0
    window_days = 30

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        events = []

        if not ctx.domain and not ctx.website:
            # No candidate URL — not_detected is the right signal, not unknown.
            events.append(
                self.ev(ctx, signal="has_website", state="observed_no", source="rule",
                        value={"reason": "no_domain_or_website"})
            )
            return DetectorResult(events=events)

        url = ctx.website or f"https://{ctx.domain}"
        host = ctx.domain or url.replace("https://", "").replace("http://", "").split("/")[0]

        # DNS check
        try:
            socket.gethostbyname(host)
            events.append(
                self.ev(ctx, signal="domain_alive", state="observed_yes", source="dns",
                        value={"host": host})
            )
        except OSError as e:
            events.append(
                self.ev(ctx, signal="domain_alive", state="observed_no", source="dns",
                        value={"host": host, "error": str(e)})
            )
            events.append(
                self.ev(ctx, signal="has_website", state="observed_no", source="dns")
            )
            return DetectorResult(events=events)

        # HTTP check
        try:
            async with httpx.AsyncClient(
                timeout=15.0,
                headers={"User-Agent": get_settings().user_agent},
                follow_redirects=True,
            ) as client:
                resp = await client.get(url)
            lowered = resp.text.lower()
            parked = any(m in lowered for m in _PARKED_MARKERS) or len(resp.text) < 200
            events.append(
                self.ev(
                    ctx,
                    signal="has_website",
                    state="observed_yes" if resp.status_code < 400 and not parked else "observed_no",
                    source="http",
                    source_url=url,
                    value={"status": resp.status_code, "length": len(resp.text)},
                )
            )
            if parked:
                events.append(
                    self.ev(ctx, signal="parked", state="observed_yes", source="http",
                            source_url=url, value={"status": resp.status_code})
                )
            else:
                events.append(self.ev(ctx, signal="parked", state="observed_no", source="http"))
        except httpx.HTTPError as e:
            events.append(self.unknown(ctx, "has_website", f"http_error:{e}"))
            events.append(self.unknown(ctx, "parked", "http_error"))

        return DetectorResult(events=events)
