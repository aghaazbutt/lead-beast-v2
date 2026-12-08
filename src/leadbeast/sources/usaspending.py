"""USAspending.gov — federal award recipients (S21).

Public API: https://api.usaspending.gov/api/v2/
Returns recipients + awards by keyword, agency, time range.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from leadbeast.core.config import get_settings
from leadbeast.core.logging import get_logger
from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord

logger = get_logger(__name__)


class UsaSpendingSource(BaseSource):
    name = "usaspending"
    source_id = "S21"
    cost_per_unit_cents = 0.0

    _URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"

    async def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        term = query.trade or query.area or "services"
        body = {
            "filters": {
                "keywords": [term],
                "award_type_codes": ["A", "B", "C", "D"],
                "time_period": [{"start_date": "2024-01-01", "end_date": "2026-12-31"}],
            },
            "fields": [
                "Recipient Name", "Award Amount", "Awarding Agency",
                "Award Type", "Start Date", "End Date", "recipient_id",
            ],
            "page": 1,
            "limit": min(query.limit, 100),
            "sort": "Award Amount",
            "order": "desc",
        }
        async with httpx.AsyncClient(
            timeout=30.0, headers={"User-Agent": get_settings().user_agent}
        ) as client:
            try:
                resp = await client.post(self._URL, json=body)
                if resp.status_code != 200:
                    logger.warning("usaspending.non_200", status=resp.status_code)
                    return
                data = resp.json()
            except httpx.HTTPError as e:
                logger.warning("usaspending.error", error=str(e))
                return

        for item in (data.get("results") or [])[: query.limit]:
            rid = item.get("recipient_id") or item.get("Recipient Name")
            if not rid:
                continue
            yield SourceRecord(
                source=self.source_id,
                external_id=str(rid),
                payload={
                    "name": item.get("Recipient Name"),
                    "award_amount": item.get("Award Amount"),
                    "agency": item.get("Awarding Agency"),
                    "award_type": item.get("Award Type"),
                    "usaspending_record": item,
                },
            )
