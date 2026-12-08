"""Google News — RSS feed (S30).

Free, public, parseable. Returns recent news about a trade+area to feed Timing
+ pressure signals.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator

import httpx

from leadbeast.core.config import get_settings
from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord


class GoogleNewsSource(BaseSource):
    name = "google_news"
    source_id = "S30"
    cost_per_unit_cents = 0.0

    _URL = "https://news.google.com/rss/search"

    async def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        q_parts = [p for p in (query.trade, query.area) if p]
        if not q_parts:
            return
        q = " ".join(q_parts)
        params = {"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"}

        async with httpx.AsyncClient(
            timeout=30.0, headers={"User-Agent": get_settings().user_agent}
        ) as client:
            try:
                resp = await client.get(self._URL, params=params)
                if resp.status_code != 200:
                    return
                text = resp.text
            except httpx.HTTPError:
                return

        # Simple RSS parse — item blocks with title/link/pubDate.
        items = re.findall(r"<item>(.*?)</item>", text, re.DOTALL)
        for i, item in enumerate(items[: query.limit]):
            title = re.search(r"<title><!\[CDATA\[(.*?)\]\]></title>", item) or re.search(r"<title>(.*?)</title>", item)
            link = re.search(r"<link>(.*?)</link>", item)
            pub = re.search(r"<pubDate>(.*?)</pubDate>", item)
            source_name = re.search(r"<source[^>]*>(.*?)</source>", item)
            yield SourceRecord(
                source=self.source_id,
                external_id=f"news:{q}:{i}",
                payload={
                    "headline": title.group(1) if title else None,
                    "url": link.group(1) if link else None,
                    "published_at": pub.group(1) if pub else None,
                    "source_name": source_name.group(1) if source_name else None,
                    "query": q,
                },
            )
