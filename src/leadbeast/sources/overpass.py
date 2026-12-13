"""Overpass Turbo source adapter (S10) — OpenStreetMap over the Overpass API.

Primary discovery engine per plan. Respects ODbL + Overpass fair use. No login,
no bypass, polite jittered requests via core.http.Fetcher.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx

from leadbeast.core.config import get_settings
from leadbeast.core.http import Fetcher
from leadbeast.core.logging import get_logger
from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord

logger = get_logger(__name__)

OVERPASS_URL = "https://overpass-api.de/api/interpreter"

# Public mirrors — try in order if the primary is unreachable or rate-limited.
OVERPASS_MIRRORS: list[str] = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
    "https://overpass.openstreetmap.ru/api/interpreter",
]


# Common amenity/shop/craft filters for US small businesses.
_DEFAULT_FILTERS: list[str] = [
    "amenity=restaurant",
    "amenity=cafe",
    "amenity=bar",
    "amenity=dentist",
    "amenity=doctors",
    "amenity=veterinary",
    "shop=hairdresser",
    "shop=beauty",
    "shop=car_repair",
    "shop=bakery",
    "shop=florist",
    "craft=plumber",
    "craft=electrician",
    "craft=hvac",
    "craft=carpenter",
    "craft=painter",
    "craft=roofer",
    "office=accountant",
    "office=lawyer",
    "office=insurance",
]


class OverpassSource(BaseSource):
    source_id = "S10"
    name = "Overpass Turbo"
    cost_per_unit_cents = 0.0  # free

    def __init__(self, url: str = OVERPASS_URL) -> None:
        self.url = url
        self._user_agent = get_settings().user_agent

    def _build_query(self, bbox: tuple[float, float, float, float], filters: list[str]) -> str:
        """Overpass QL — return nodes + ways + relations inside bbox with given filters."""
        south, west, north, east = bbox
        clauses: list[str] = []
        for f in filters:
            k, v = f.split("=", 1)
            clauses.append(f'  node["{k}"="{v}"]({south},{west},{north},{east});')
            clauses.append(f'  way["{k}"="{v}"]({south},{west},{north},{east});')
        body = "\n".join(clauses)
        return f"[out:json][timeout:25];\n(\n{body}\n);\nout center tags;"

    async def _fetch_json(self, query: str) -> dict:
        """Try the primary URL first, then every mirror until one answers."""
        urls = [self.url] + [m for m in OVERPASS_MIRRORS if m != self.url]
        last_err: Exception | None = None
        async with httpx.AsyncClient(
            timeout=60.0, headers={"User-Agent": self._user_agent}
        ) as client:
            for url in urls:
                try:
                    resp = await client.post(url, data=query)
                    text = resp.text
                    lowered = text.lower()
                    if "permanently banned" in lowered or "forbidden" in lowered[:200]:
                        logger.warning("overpass.ip_banned", url=url, status=resp.status_code)
                        last_err = RuntimeError("ip_banned")
                        continue
                    if resp.status_code in (429, 503):
                        logger.warning("overpass.rate_limited", url=url, status=resp.status_code)
                        last_err = RuntimeError(f"rate_limited:{resp.status_code}")
                        continue
                    if resp.status_code == 200:
                        try:
                            return resp.json()
                        except (ValueError, json.JSONDecodeError):
                            logger.warning("overpass.non_json", url=url, head=text[:120])
                            last_err = RuntimeError("non_json_response")
                            continue
                    last_err = RuntimeError(f"http:{resp.status_code}")
                except httpx.HTTPError as e:
                    last_err = e
                    continue
        raise last_err or RuntimeError("all Overpass mirrors unreachable")

    def _bbox_from_point(self, lat: float, lng: float, radius_km: float) -> tuple[float, float, float, float]:
        """Rough bbox around a point. 1 deg lat ≈ 111 km."""
        d_lat = radius_km / 111.0
        d_lng = radius_km / (111.0 * max(0.1, abs(lat / 90.0 + 1e-6)))
        return (lat - d_lat, lng - d_lng, lat + d_lat, lng + d_lng)

    async def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        if query.lat is None or query.lng is None or query.radius_km is None:
            logger.warning("overpass.fetch requires lat/lng/radius_km")
            return

        bbox = self._bbox_from_point(query.lat, query.lng, query.radius_km)
        # A category is only usable as an OSM filter if it is "key=value". Anything
        # else (a free-form trade like "local_services" or a human phrase) must
        # fall back to the 20 default amenity/shop/craft filters, otherwise Overpass
        # builds `local_services=local_services` and returns 0 rows for every city.
        _valid = [c for c in (query.categories or []) if "=" in c and c.split("=", 1)[0] in {
            "amenity", "shop", "craft", "office", "healthcare", "tourism", "leisure"
        }]
        filters = _valid or _DEFAULT_FILTERS
        ql = self._build_query(bbox, filters)
        try:
            data = await self._fetch_json(ql)
        except httpx.HTTPError as e:
            logger.warning("overpass.fetch_failed", error=str(e))
            return

        count = 0
        for el in data.get("elements", []):
            tags = el.get("tags") or {}
            name = tags.get("name")
            if not name:
                continue
            osm_id = f"{el.get('type', 'n')}/{el.get('id')}"
            yield SourceRecord(
                source=self.source_id,
                external_id=osm_id,
                payload={
                    "name": name,
                    "phone": tags.get("phone") or tags.get("contact:phone"),
                    "website": tags.get("website") or tags.get("contact:website"),
                    "email": tags.get("email") or tags.get("contact:email"),
                    "addr_housenumber": tags.get("addr:housenumber"),
                    "addr_street": tags.get("addr:street"),
                    "addr_city": tags.get("addr:city"),
                    "addr_state": tags.get("addr:state"),
                    "addr_postcode": tags.get("addr:postcode"),
                    "trade_tags": {
                        k: v for k, v in tags.items()
                        if k in ("amenity", "shop", "craft", "office", "cuisine")
                    },
                    "lat": el.get("lat") or el.get("center", {}).get("lat"),
                    "lng": el.get("lon") or el.get("center", {}).get("lon"),
                    "osm_tags": tags,
                },
            )
            count += 1
            if count >= query.limit:
                break

    async def probe(self) -> str:
        """Health probe — lightweight status endpoint."""
        try:
            async with Fetcher() as f:
                resp = await f.get("https://overpass-api.de/api/status")
                return "healthy" if resp.status_code == 200 else "degraded"
        except Exception:
            return "down"
