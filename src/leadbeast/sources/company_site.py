"""Company website discovery (S42).

Given a domain, fetches the homepage + /about + /team + /contact pages and
extracts ownership + services signals. Not a crawler of other sites — only the
business's own domain.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from leadbeast.core.config import get_settings
from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord


_PAGES = ["", "/about", "/about-us", "/team", "/contact", "/services", "/pricing"]


class CompanySiteSource(BaseSource):
    name = "company_site"
    source_id = "S42"
    cost_per_unit_cents = 0.0

    async def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        domain = (query.area or "").strip()
        if not domain:
            return
        base = domain if domain.startswith("http") else f"https://{domain}"
        async with httpx.AsyncClient(
            timeout=15.0,
            headers={"User-Agent": get_settings().user_agent},
            follow_redirects=True,
        ) as client:
            for path in _PAGES[: query.limit]:
                url = base + path
                try:
                    resp = await client.get(url)
                    if resp.status_code != 200:
                        continue
                    yield SourceRecord(
                        source=self.source_id,
                        external_id=f"site:{url}",
                        payload={
                            "url": url,
                            "status": resp.status_code,
                            "length": len(resp.text),
                            "html": resp.text[:200000],  # cap storage
                        },
                    )
                except httpx.HTTPError:
                    continue
