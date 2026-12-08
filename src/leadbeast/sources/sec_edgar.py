"""SEC EDGAR — public company filings (S22).

Uses the free EDGAR full-text search JSON endpoint. Includes company name,
CIK, filing count. Per SEC fair-access policy we send a descriptive User-Agent.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from leadbeast.core.config import get_settings
from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord


class SecEdgarSource(BaseSource):
    name = "sec_edgar"
    source_id = "S22"
    cost_per_unit_cents = 0.0

    _URL = "https://efts.sec.gov/LATEST/search-index"

    async def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        term = query.trade or query.area or ""
        if not term:
            return
        params = {"q": term, "dateRange": "custom", "startdt": "2024-01-01", "forms": "10-K,10-Q"}
        async with httpx.AsyncClient(
            timeout=30.0,
            headers={"User-Agent": get_settings().user_agent, "Accept": "application/json"},
        ) as client:
            try:
                resp = await client.get(self._URL, params=params)
                if resp.status_code != 200:
                    return
                data = resp.json()
            except httpx.HTTPError:
                return

        hits = (data.get("hits") or {}).get("hits") or []
        for h in hits[: query.limit]:
            src = h.get("_source") or {}
            cik = src.get("ciks", [None])[0]
            if not cik:
                continue
            yield SourceRecord(
                source=self.source_id,
                external_id=str(cik),
                payload={
                    "name": src.get("display_names", [None])[0],
                    "cik": cik,
                    "form_type": src.get("form"),
                    "filed_at": src.get("file_date"),
                    "sec_hit": src,
                },
            )
