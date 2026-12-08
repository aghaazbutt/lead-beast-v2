"""Google PageSpeed Insights (S37).

Free public API. Returns Lighthouse scores (performance, accessibility, SEO).
No API key required for low-volume use; `LB_PAGESPEED_API_KEY` extends quota.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from leadbeast.core.config import get_settings
from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord


class PageSpeedSource(BaseSource):
    name = "pagespeed"
    source_id = "S37"
    cost_per_unit_cents = 0.0

    _URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"

    async def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        url = (query.area or "").strip()
        if not url:
            return
        params: dict[str, str] = {
            "url": url if url.startswith("http") else f"https://{url}",
            "strategy": "mobile",
            "category": "performance",
        }
        async with httpx.AsyncClient(
            timeout=60.0, headers={"User-Agent": get_settings().user_agent}
        ) as client:
            try:
                resp = await client.get(self._URL, params=params)
                if resp.status_code != 200:
                    return
                data = resp.json()
            except httpx.HTTPError:
                return

        lhr = (data.get("lighthouseResult") or {})
        perf = (lhr.get("categories", {}).get("performance") or {}).get("score")
        yield SourceRecord(
            source=self.source_id,
            external_id=f"pagespeed:{url}:mobile",
            payload={
                "url": url,
                "performance_score": perf,
                "lcp_ms": lhr.get("audits", {}).get("largest-contentful-paint", {}).get("numericValue"),
                "cls": lhr.get("audits", {}).get("cumulative-layout-shift", {}).get("numericValue"),
                "lighthouse_result": {k: v for k, v in lhr.items() if k != "audits"},
            },
        )
