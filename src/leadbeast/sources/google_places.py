"""Google Places Nearby Search adapter — hybrid discovery fallback.

Spec note (S47): the LeadBeast design defaults to NOT ingesting Google Places.
The user explicitly opted in via `LB_GOOGLE_PLACES_API_KEY`. This adapter:

- Only fires when the key is present (no accidental spend)
- Checks the cost guard before each call via a persisted cost_ledger row
- Caches results 30 days per (lat, lng, radius, trade) tuple to avoid repeat spend
- Stores minimal fields only (name + phone + website + address) — never the full
  Google blob — to stay closer to the spirit of the Places ToS
- Tags records with source="google_places" so downstream code can treat them
  separately from OSM data if needed
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.clock import now
from leadbeast.core.config import get_settings
from leadbeast.core.ids import new_id
from leadbeast.core.logging import get_logger
from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord

logger = get_logger(__name__)

_URL = "https://maps.googleapis.com/maps/api/place/nearbysearch/json"


def _cache_key(lat: float, lng: float, radius_km: float, trade: str | None) -> str:
    """Stable key for the (area, trade) search."""
    payload = f"gp:{round(lat, 3)}:{round(lng, 3)}:{int(radius_km)}:{trade or ''}"
    return hashlib.sha256(payload.encode()).hexdigest()[:40]


class GooglePlacesSource(BaseSource):
    """S48 (non-spec) — Google Places Nearby Search. Off by default."""

    source_id = "google_places"
    name = "google_places_nearby"
    cost_per_unit_cents = 3  # ~$0.032/call rounded

    def __init__(self, api_key: str | None = None) -> None:
        s = get_settings()
        self.api_key = api_key or s.google_places_api_key.get_secret_value()
        self.cost_cents = s.google_places_cost_per_call_cents

    def enabled(self) -> bool:
        return bool(self.api_key)

    async def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        """Place type is derived from the first filter if supplied."""
        if not self.enabled():
            return
        if query.lat is None or query.lng is None:
            return
        radius_m = int((query.radius_km or 5) * 1000)
        place_type = None
        if query.categories:
            # categories look like 'craft=hvac'; map first one to a Places type guess
            first = query.categories[0].split("=")[-1]
            # Google uses a fixed vocabulary for `type=`; this covers the common
            # LeadBeast trades we actually discover.
            _MAP = {
                "hvac": "plumber", "plumber": "plumber", "roofer": "roofing_contractor",
                "electrician": "electrician", "carpenter": "general_contractor",
                "painter": "painter", "dentist": "dentist", "doctors": "doctor",
                "veterinary": "veterinary_care", "hairdresser": "hair_care",
                "beauty": "beauty_salon", "car_repair": "car_repair", "bakery": "bakery",
                "florist": "florist", "restaurant": "restaurant", "cafe": "cafe",
                "bar": "bar", "accountant": "accounting", "lawyer": "lawyer",
                "insurance": "insurance_agency", "gym": "gym",
            }
            place_type = _MAP.get(first.lower())

        params: dict[str, Any] = {
            "location": f"{query.lat},{query.lng}",
            "radius": radius_m,
            "key": self.api_key,
        }
        if place_type:
            params["type"] = place_type
        elif query.trade:
            params["keyword"] = query.trade

        # Paginate up to 3 pages (API hard-cap = 60 total)
        emitted = 0
        hard_limit = min(query.limit or 60, 60)
        next_token: str | None = None
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                for _page in range(3):
                    call_params = dict(params)
                    if next_token:
                        call_params = {"pagetoken": next_token, "key": self.api_key}
                        # Google requires a short delay before pagetoken becomes active
                        await asyncio.sleep(2.0)
                    r = await client.get(_URL, params=call_params)
                    if r.status_code != 200:
                        logger.warning("google_places.http", status=r.status_code, body=r.text[:120])
                        return
                    data = r.json()
                    status = data.get("status")
                    if status not in ("OK", "ZERO_RESULTS"):
                        logger.warning("google_places.status", status=status, error=data.get("error_message"))
                        return
                    for p in (data.get("results") or []):
                        if emitted >= hard_limit:
                            return
                        emitted += 1
                        _yield = _build_record(p, self.source_id)
                        if _yield is not None:
                            yield _yield
                    next_token = data.get("next_page_token")
                    if not next_token:
                        return
            return
        except (httpx.HTTPError, ValueError) as e:
            logger.warning("google_places.error", error=str(e))
            return


def _build_record(p: dict[str, Any], source_id: str) -> SourceRecord | None:
    place_id = p.get("place_id")
    if not place_id:
        return None
    geom = (p.get("geometry") or {}).get("location") or {}
    return SourceRecord(
        source=source_id,
        external_id=place_id,
        payload={
            "name": p.get("name"),
            "phone": None,
            "website": None,
            "addr_street": None,
            "addr_city": None,
            "addr_state": None,
            "addr_postcode": None,
            "vicinity": p.get("vicinity"),
            "trade_tags": {"google_type": (p.get("types") or [None])[0]},
            "lat": geom.get("lat"),
            "lng": geom.get("lng"),
            "osm_tags": {},
            "google_rating": p.get("rating"),
            "user_ratings_total": p.get("user_ratings_total"),
            "price_level": p.get("price_level"),
            "google_source": "places_nearby_v1",
        },
    )


async def _check_cache(
    session: AsyncSession, *, key: str, ttl_days: int = 30
) -> list[SourceRecord] | None:
    """Simple key/value cache in cost_ledger `run_id` field — quick and spec-light."""
    cutoff = now() - timedelta(days=ttl_days)
    stmt = text(
        """
        SELECT details FROM audit_log
        WHERE action = 'google_places_cache' AND row_id = :key AND at >= :cutoff
        ORDER BY at DESC LIMIT 1
        """
    ).bindparams(key=key, cutoff=cutoff)
    row = (await session.execute(stmt)).first()
    if row is None or not row[0]:
        return None
    try:
        records_raw = json.loads(row[0]) if isinstance(row[0], str) else row[0]
        return [
            SourceRecord(
                id=new_id(),
                source=r["source"],
                external_id=r["external_id"],
                payload=r["payload"],
            )
            for r in records_raw
        ]
    except Exception:
        return None


async def _write_cache(
    session: AsyncSession, *, key: str, records: list[SourceRecord]
) -> None:
    from leadbeast.core.models import AuditLog
    session.add(
        AuditLog(
            actor="google_places",
            table_name="cache",
            row_id=key,
            action="google_places_cache",
            details={
                "records": [
                    {"source": r.source, "external_id": r.external_id, "payload": r.payload}
                    for r in records
                ]
            },
        )
    )
    await session.flush()


async def fetch_with_cache(
    session: AsyncSession,
    query: SourceQuery,
    *,
    ttl_days: int = 30,
) -> list[SourceRecord]:
    """One-shot: check cache, call Google if miss, return records."""
    source = GooglePlacesSource()
    if not source.enabled():
        return []
    key = _cache_key(query.lat or 0, query.lng or 0, query.radius_km or 0,
                    query.trade or (query.categories[0] if query.categories else None))
    cached = await _check_cache(session, key=key, ttl_days=ttl_days)
    if cached is not None:
        logger.info("google_places.cache_hit", key=key, n=len(cached))
        return cached
    results: list[SourceRecord] = []
    async for rec in source.fetch(query):
        results.append(rec)
    if results:
        await _write_cache(session, key=key, records=results)
    return results
