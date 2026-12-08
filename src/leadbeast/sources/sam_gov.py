"""SAM.gov — Entity Information (S19) and Contract Opportunities (S20).

SAM.gov publishes the entity-information and opportunities search as JSON. The
entity API needs an API key for high-volume use; the public opportunities search
page has a documented JSON interface we can hit politely.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from leadbeast.core.config import get_settings
from leadbeast.core.logging import get_logger
from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord

logger = get_logger(__name__)


class SamEntitiesSource(BaseSource):
    """S19 — SAM.gov Entity Information.

    Public "basic" information; full details require API key. We respect that
    boundary and only read what the public JSON surface exposes.
    """

    name = "sam_gov_entities"
    source_id = "S19"
    cost_per_unit_cents = 0.0

    _URL = "https://sam.gov/api/prod/sgs/v1/search/"

    async def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        term = query.trade or query.area or "small business"
        params = {
            "random": "",
            "index": "sam",
            "page": 0,
            "sort": "-modifiedDate",
            "size": min(query.limit, 25),
            "q": term,
            "qMode": "ALL",
        }
        async with httpx.AsyncClient(
            timeout=30.0, headers={"User-Agent": get_settings().user_agent}
        ) as client:
            try:
                resp = await client.get(self._URL, params=params)
                if resp.status_code != 200:
                    logger.warning("sam.entities.non_200", status=resp.status_code)
                    return
                data = resp.json()
            except httpx.HTTPError as e:
                logger.warning("sam.entities.error", error=str(e))
                return

        for item in (data.get("_embedded", {}).get("results") or [])[: query.limit]:
            ueid = item.get("ueiSAM") or item.get("duns")
            if not ueid:
                continue
            yield SourceRecord(
                source=self.source_id,
                external_id=str(ueid),
                payload={
                    "name": item.get("entityRegistration", {}).get("legalBusinessName")
                            or item.get("legalBusinessName") or item.get("name"),
                    "uei": ueid,
                    "address": item.get("coreData", {}).get("physicalAddress"),
                    "registration_status": item.get("entityRegistration", {}).get("registrationStatus"),
                    "cage_code": item.get("entityRegistration", {}).get("cageCode"),
                    "sam_record": item,
                },
            )


class SamOpportunitiesSource(BaseSource):
    """S20 — SAM.gov Contract Opportunities (federal procurement)."""

    name = "sam_gov_opportunities"
    source_id = "S20"
    cost_per_unit_cents = 0.0

    _URL = "https://sam.gov/api/prod/sgs/v1/search/"

    async def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        term = query.trade or "services"
        params = {
            "random": "",
            "index": "opp",
            "page": 0,
            "sort": "-modifiedDate",
            "size": min(query.limit, 25),
            "q": term,
            "qMode": "ALL",
        }
        async with httpx.AsyncClient(
            timeout=30.0, headers={"User-Agent": get_settings().user_agent}
        ) as client:
            try:
                resp = await client.get(self._URL, params=params)
                if resp.status_code != 200:
                    return
                data = resp.json()
            except httpx.HTTPError as e:
                logger.warning("sam.opps.error", error=str(e))
                return

        for item in (data.get("_embedded", {}).get("results") or [])[: query.limit]:
            notice_id = item.get("noticeId")
            if not notice_id:
                continue
            yield SourceRecord(
                source=self.source_id,
                external_id=str(notice_id),
                payload={
                    "name": item.get("title"),
                    "agency": item.get("fullParentPathName"),
                    "naics": item.get("naics"),
                    "set_aside": item.get("typeOfSetAsideDescription"),
                    "response_deadline": item.get("responseDeadLine"),
                    "sam_opportunity": item,
                },
            )
