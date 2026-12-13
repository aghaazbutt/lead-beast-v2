"""Nominatim geocoder — free OSM-powered forward + reverse geocoding (Dev Spec §22).

Public Nominatim has a strict 1 req/sec limit. We respect it. Self-hosted
Nominatim removes the limit if you later install it on your server.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from leadbeast.core.config import get_settings
from leadbeast.core.logging import get_logger

logger = get_logger(__name__)

_NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"


@dataclass(frozen=True)
class GeocodeResult:
    lat: float
    lng: float
    label: str
    confidence: float  # 0..1 from importance score
    raw: dict | None = None


class NominatimGeocoder:
    """Forward geocoding only for v1 (reverse added when needed)."""

    name = "nominatim"

    def __init__(self, url: str = _NOMINATIM_URL) -> None:
        self.url = url

    async def forward(self, query: str) -> GeocodeResult | None:
        if not query or not query.strip():
            return None
        params = {
            "q": query.strip(),
            "format": "json",
            "limit": "1",
            "addressdetails": "1",
        }
        try:
            async with httpx.AsyncClient(
                timeout=15.0,
                headers={
                    "User-Agent": get_settings().user_agent,
                    "Accept": "application/json",
                },
            ) as client:
                resp = await client.get(self.url, params=params)
            if resp.status_code != 200:
                logger.warning("nominatim.non_200", status=resp.status_code, query=query)
                return None
            hits = resp.json()
        except (httpx.HTTPError, ValueError) as e:
            logger.warning("nominatim.error", query=query, error=str(e))
            return None
        if not hits:
            return None
        h = hits[0]
        try:
            return GeocodeResult(
                lat=float(h["lat"]),
                lng=float(h["lon"]),
                label=h.get("display_name", query),
                confidence=min(1.0, float(h.get("importance", 0.5))),
                raw=h,
            )
        except (KeyError, TypeError, ValueError):
            return None


class GooglePlacesGeocoder:
    """Google Maps Geocoding API — used when `LB_GOOGLE_PLACES_API_KEY` is set.

    Resolves international addresses (e.g. 'Gulberg 3, Lahore') that Nominatim
    routinely misses. Called from `geocode()` below when a key is present.
    """

    name = "google"
    _URL = "https://maps.googleapis.com/maps/api/geocode/json"

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    async def forward(self, query: str) -> GeocodeResult | None:
        if not query or not query.strip():
            return None
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.get(
                    self._URL,
                    params={"address": query.strip(), "key": self.api_key},
                )
            if resp.status_code != 200:
                logger.warning("google_geocode.non_200", status=resp.status_code, query=query)
                return None
            data = resp.json()
        except (httpx.HTTPError, ValueError) as e:
            logger.warning("google_geocode.error", query=query, error=str(e))
            return None
        results = data.get("results") or []
        if not results:
            return None
        top = results[0]
        loc = (top.get("geometry") or {}).get("location") or {}
        try:
            return GeocodeResult(
                lat=float(loc["lat"]),
                lng=float(loc["lng"]),
                label=top.get("formatted_address", query),
                confidence=1.0,
                raw=top,
            )
        except (KeyError, TypeError, ValueError):
            return None


async def geocode(query: str) -> GeocodeResult | None:
    """Convenience wrapper — Google first (when keyed), Nominatim fallback.

    Why Google first: Nominatim misses many international addresses
    ('Gulberg 3, Lahore', etc.) and the campaign-discover path used to fall
    back to a hard-coded Albany, NY coord when that happened.
    """
    key = get_settings().google_places_api_key.get_secret_value()
    if key:
        g = await GooglePlacesGeocoder(key).forward(query)
        if g is not None:
            return g
    return await NominatimGeocoder().forward(query)
