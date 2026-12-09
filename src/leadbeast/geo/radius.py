"""PostGIS radius queries — Dev Spec §22.3."""

from __future__ import annotations

from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession


async def businesses_in_radius(
    session: AsyncSession,
    *,
    lat: float,
    lng: float,
    radius_km: float,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Return businesses within radius_km of (lat, lng), closest first.

    Uses PostGIS ST_DWithin against the business.geom GIST index.
    """
    radius_m = radius_km * 1000.0
    stmt = text(
        """
        SELECT id, canonical_name, trade, lat, lng, size_band, status,
               ST_Distance(geom, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography) AS distance_m
        FROM business
        WHERE geom IS NOT NULL
          AND ST_DWithin(geom, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography, :radius_m)
        ORDER BY distance_m ASC
        LIMIT :limit
        """
    ).bindparams(
        bindparam("lat", lat),
        bindparam("lng", lng),
        bindparam("radius_m", radius_m),
        bindparam("limit", limit),
    )
    rows = (await session.execute(stmt)).mappings().all()
    return [dict(r) for r in rows]
