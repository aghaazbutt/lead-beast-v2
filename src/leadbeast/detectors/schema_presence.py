"""schema_presence detector — Dev Spec §26.4.

Detects JSON-LD and microdata on the home page. Severity scales with how many of
the expected types (LocalBusiness, Service, Review, AggregateRating) are present.
"""

from __future__ import annotations

import json
import re

import httpx

from leadbeast.core.config import get_settings
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector

_JSON_LD_RE = re.compile(
    r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)
_MICRODATA_RE = re.compile(r'itemtype=["\']https?://schema\.org/([A-Za-z]+)["\']')
_EXPECTED: set[str] = {"LocalBusiness", "Service", "Review", "AggregateRating"}


def _extract_types(html: str) -> set[str]:
    types: set[str] = set()
    for block in _JSON_LD_RE.findall(html):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        for item in data if isinstance(data, list) else [data]:
            t = item.get("@type") if isinstance(item, dict) else None
            if isinstance(t, str):
                types.add(t)
            elif isinstance(t, list):
                types.update(x for x in t if isinstance(x, str))
    types.update(_MICRODATA_RE.findall(html))
    return types


@detector
class SchemaPresence(Detector):
    name = "schema_presence"
    version = "1"
    produces = ("schema_presence",)
    needs_render = False
    cost_cents = 0
    window_days = 90

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        url = ctx.website or (f"https://{ctx.domain}" if ctx.domain else None)
        if not url:
            return DetectorResult(events=[self.unknown(ctx, "schema_presence", "no_url")])
        try:
            async with httpx.AsyncClient(
                timeout=20.0,
                headers={"User-Agent": get_settings().user_agent},
                follow_redirects=True,
            ) as client:
                resp = await client.get(url)
        except httpx.HTTPError as e:
            return DetectorResult(events=[self.unknown(ctx, "schema_presence", f"http_error:{e}")])

        found = _extract_types(resp.text)
        coverage = round(len(_EXPECTED & found) / len(_EXPECTED), 2)
        state = "observed_yes" if found else "not_detected"
        return DetectorResult(
            events=[
                self.ev(ctx, signal="schema_presence", state=state, source="http",
                        source_url=str(resp.url),
                        value={"types_found": sorted(found), "coverage": coverage}),
            ]
        )
