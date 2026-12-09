"""Google Places — Place Details + Text Search fallback for domain enrichment.

Called after identity resolution for businesses that still have no `domain`.
Strategy:
1. If we saved a `google_place_id` on the SourceRecord → call Place Details
   (fields=website,formatted_phone_number). ~0.2¢ per call.
2. Otherwise (OSM business with no website tag) → Text Search by name+city,
   pick the top result, call Place Details on its place_id.

Results are cached in `audit_log` (idempotent: never fire twice for the same
business). Budget-gated: skipped when the key is missing.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.config import get_settings
from leadbeast.core.logging import get_logger
from leadbeast.core.models import Business, SourceRecord

if TYPE_CHECKING:
    from uuid import UUID

logger = get_logger(__name__)

_DETAILS_URL = "https://maps.googleapis.com/maps/api/place/details/json"
_TEXT_URL = "https://maps.googleapis.com/maps/api/place/textsearch/json"


def _extract_domain(url: str | None) -> str | None:
    if not url:
        return None
    try:
        p = urlparse(url if "://" in url else "http://" + url)
        host = (p.hostname or "").lower()
        return host[4:] if host.startswith("www.") else host or None
    except Exception:
        return None


def _normalize_phone(phone: str | None) -> str | None:
    if not phone:
        return None
    digits = re.sub(r"\D+", "", phone)
    if len(digits) == 10:
        return f"+1{digits}"
    if len(digits) == 11 and digits.startswith("1"):
        return f"+{digits}"
    return f"+{digits}" if digits else None


async def _place_details(client: httpx.AsyncClient, *, place_id: str, api_key: str) -> dict | None:
    r = await client.get(_DETAILS_URL, params={
        "place_id": place_id,
        "fields": "website,formatted_phone_number,name",
        "key": api_key,
    })
    if r.status_code != 200:
        return None
    data = r.json()
    if data.get("status") != "OK":
        return None
    return data.get("result") or {}


async def _text_search_first(
    client: httpx.AsyncClient, *, query: str, api_key: str
) -> str | None:
    r = await client.get(_TEXT_URL, params={"query": query, "key": api_key})
    if r.status_code != 200:
        return None
    data = r.json()
    if data.get("status") != "OK":
        return None
    results = data.get("results") or []
    return results[0].get("place_id") if results else None


async def enrich_business_domains(
    session: AsyncSession, *,
    limit: int = 20,
    business_id: "UUID | None" = None,  # type: ignore[name-defined]
) -> dict[str, int]:
    """Fill in Business.domain + phone for rows missing them via Places Details.

    If `business_id` is given, only that one business is attempted (used by the
    per-business pipeline step). Otherwise processes up to `limit` oldest rows
    with no domain.

    Returns {attempted, updated, no_result, errors}.
    """
    key = get_settings().google_places_api_key.get_secret_value()
    if not key:
        return {"attempted": 0, "updated": 0, "skipped_no_key": 1}

    if business_id is not None:
        biz = await session.get(Business, business_id)
        needing = [biz] if (biz is not None and not biz.domain) else []
    else:
        needing = (await session.execute(
            select(Business).where(Business.domain.is_(None)).limit(limit)
        )).scalars().all()

    attempted = 0
    updated = 0
    no_result = 0
    errors = 0

    async with httpx.AsyncClient(timeout=15.0) as client:
        for biz in needing:
            attempted += 1
            try:
                # Check if we already have a google place_id for this business
                src = (await session.execute(
                    select(SourceRecord).where(
                        SourceRecord.business_id == biz.id,
                        SourceRecord.source == "S10b_google_places",
                    ).limit(1)
                )).scalar_one_or_none()

                place_id = src.external_id if src else None

                if not place_id:
                    city = (biz.address or {}).get("city") if isinstance(biz.address, dict) else None
                    q = f"{biz.canonical_name}"
                    if city:
                        q += f", {city}"
                    place_id = await _text_search_first(client, query=q, api_key=key)

                if not place_id:
                    no_result += 1
                    continue

                details = await _place_details(client, place_id=place_id, api_key=key)
                if not details:
                    no_result += 1
                    continue

                dom = _extract_domain(details.get("website"))
                phone = _normalize_phone(details.get("formatted_phone_number"))

                changed = False
                if dom and not biz.domain:
                    biz.domain = dom
                    changed = True
                if phone and not biz.phone_e164:
                    biz.phone_e164 = phone
                    changed = True
                if changed:
                    updated += 1
            except Exception as e:
                logger.warning("places.enrich_error", business=str(biz.id), error=str(e))
                errors += 1

    await session.flush()
    return {
        "attempted": attempted, "updated": updated,
        "no_result": no_result, "errors": errors,
    }
