"""SSL Labs — Qualys SSL Server Test (S39).

Free API. One scan is slow (~60s). We fetch cached results only — no new scan
triggers unless the operator explicitly asks.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from leadbeast.core.config import get_settings
from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord


class SSLLabsSource(BaseSource):
    name = "ssl_labs"
    source_id = "S39"
    cost_per_unit_cents = 0.0

    _URL = "https://api.ssllabs.com/api/v3/analyze"

    async def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        host = (query.area or "").strip()
        if not host:
            return
        params = {
            "host": host,
            "publish": "off",
            "fromCache": "on",
            "maxAge": "24",
            "all": "done",
        }
        async with httpx.AsyncClient(
            timeout=30.0, headers={"User-Agent": get_settings().user_agent}
        ) as client:
            try:
                resp = await client.get(self._URL, params=params)
                if resp.status_code != 200:
                    return
                data = resp.json()
            except httpx.HTTPError:
                return
        if data.get("status") != "READY":
            return
        grade = None
        endpoints = data.get("endpoints") or []
        if endpoints:
            grade = endpoints[0].get("grade")
        yield SourceRecord(
            source=self.source_id,
            external_id=f"ssllabs:{host}",
            payload={
                "host": host,
                "grade": grade,
                "test_time": data.get("testTime"),
                "ssllabs_report": data,
            },
        )
