"""Wayback Machine — Internet Archive availability + history (S41).

Given a URL, returns the first/last-known snapshot timestamps. Useful for
business-age inference and detecting sites that have gone stale.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from leadbeast.core.config import get_settings
from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord


class WaybackSource(BaseSource):
    name = "wayback"
    source_id = "S41"
    cost_per_unit_cents = 0.0

    _URL = "http://archive.org/wayback/available"

    async def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        url = (query.area or "").strip()
        if not url:
            return
        async with httpx.AsyncClient(
            timeout=20.0, headers={"User-Agent": get_settings().user_agent}
        ) as client:
            try:
                resp = await client.get(self._URL, params={"url": url})
                if resp.status_code != 200:
                    return
                data = resp.json()
            except httpx.HTTPError:
                return
        snap = data.get("archived_snapshots", {}).get("closest") or {}
        if not snap:
            return
        yield SourceRecord(
            source=self.source_id,
            external_id=f"wayback:{url}",
            payload={
                "url": url,
                "snapshot_timestamp": snap.get("timestamp"),
                "snapshot_url": snap.get("url"),
                "available": snap.get("available"),
                "status": snap.get("status"),
            },
        )
