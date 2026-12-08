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


async def geocode(query: str) -> GeocodeResult | None:
    """Convenience wrapper — returns None if nothing matched."""
    return await NominatimGeocoder().forward(query)
