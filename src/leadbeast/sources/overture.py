"""Overture Maps adapter — primary discovery source per spec v1.4 §3.

Overture publishes a free, bulk `places` dataset (US + global) as Parquet
files on S3. We query it in place with DuckDB's httpfs + parquet readers —
no bulk download, no API key, no ToS surprise (CDLA-Permissive 2.0).

Why primary (not OSM): Overture merges Meta + Microsoft + TomTom data and
is much denser for US small businesses than OSM. OSM remains the
secondary fallback for the same geo.

Config knob: `LB_OVERTURE_RELEASE` picks the published release
(default `2026-10-23.0`, the latest at time of writing). Override with
`LB_OVERTURE_S3_PREFIX` for a pinned URL.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from leadbeast.core.config import get_settings
from leadbeast.core.ids import new_id
from leadbeast.core.logging import get_logger
from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord

logger = get_logger(__name__)


_DEFAULT_RELEASE = "2026-10-21.0"
_PLACES_URL_TPL = (
    "s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*"
)


def _bbox_from_radius(lat: float, lng: float, radius_km: float) -> tuple[float, float, float, float]:
    """Return (minx, miny, maxx, maxy) for a point + radius in km.

    Approximate: 1° lat ≈ 111 km; 1° lng ≈ 111 * cos(lat) km. Fine for 25 km
    discovery bounding boxes — the adapter still filters in-polygon later.
    """
    import math
    dlat = radius_km / 111.0
    dlng = radius_km / (111.0 * max(0.1, math.cos(math.radians(lat))))
    return (lng - dlng, lat - dlat, lng + dlng, lat + dlat)


def _duckdb_query(sql: str, params: list[Any]) -> list[dict[str, Any]]:
    """Run a blocking DuckDB query and return rows as dicts.

    DuckDB is sync; we call this from a thread via run_in_executor so the
    event loop isn't blocked. httpfs + parquet extensions are loaded on
    first use.
    """
    import duckdb
    con = duckdb.connect(database=":memory:")
    con.execute("INSTALL httpfs; LOAD httpfs;")
    con.execute("INSTALL parquet; LOAD parquet;")
    con.execute("SET s3_region='us-west-2';")
    cur = con.execute(sql, params)
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r, strict=False)) for r in cur.fetchall()]
    con.close()
    return rows


def _first_value(items: Any) -> str | None:
    """Pull a URL/phone out of an Overture list field.

    Overture ships these as a list that in some releases contains plain
    strings, in others contains structs like {"value": "...", "confidence": …}
    (DuckDB returns structs as dicts). `str(item)` on a struct serialises the
    whole dict and breaks downstream URL/phone normalisation, so every website
    silently becomes empty and every draft falsely claims "no website". Walk
    the list and prefer the first .value / .url entry; fall back to bare
    strings. This is defensive against future shape drift too.
    """
    if not isinstance(items, list):
        return None
    for item in items:
        if isinstance(item, dict):
            v = item.get("value") or item.get("url") or item.get("number")
            if v:
                return str(v).strip() or None
        elif isinstance(item, str):
            s = item.strip()
            if s:
                return s
    return None


def _extract_phone(row: dict[str, Any]) -> str | None:
    return _first_value(row.get("phones"))


def _extract_website(row: dict[str, Any]) -> str | None:
    return _first_value(row.get("websites"))


def _extract_categories(row: dict[str, Any]) -> list[str]:
    out = []
    primary = row.get("primary_cat")
    if primary:
        out.append(str(primary))
    alt = row.get("alt_cats") or []
    if isinstance(alt, list):
        out.extend(str(x) for x in alt)
    return out[:5]


def _trade_to_overture_taxonomy(trade: str | None) -> list[str]:
    """Map our trade vocabulary to Overture `taxonomy.primary` values.

    Overture publishes a flat leaf like `plumbing` / `hvac_service`
    (verified against the 2026-10-21.0 release in Pasadena). We match on
    equality for precision; add aliases where the trade has synonymous
    leaves.
    """
    m = {
        "plumber": ["plumbing"],
        "plumbing": ["plumbing"],
        "hvac": ["hvac_service", "heating_cooling"],
        "electrician": ["electrician", "electrical_service"],
        "electrical": ["electrician", "electrical_service"],
        "roofing": ["roofing", "roofer"],
        "roofer": ["roofing", "roofer"],
        "builder": ["general_contractor", "building_construction", "home_construction", "contractor"],
        "building": ["general_contractor", "building_construction", "home_construction", "contractor"],
        "contractor": ["general_contractor", "contractor", "building_construction"],
        "landscaping": ["landscaping", "lawn_service"],
        "cleaning": ["cleaning_service", "home_cleaning"],
        "dentist": ["dentist"],
        "doctor": ["doctor", "medical_clinic"],
        "restaurant": ["restaurant"],
        "cafe": ["cafe", "coffee_shop"],
    }
    return m.get((trade or "").lower(), [])


class OvertureSource(BaseSource):
    """S110 (new) — Overture Maps Places bulk Parquet on S3.

    `enabled()` returns False when DuckDB can't be imported so the
    pipeline falls through to OSM cleanly on constrained environments.
    """

    source_id = "overture"
    name = "overture_places"
    cost_per_unit_cents = 0.0  # free dataset, S3 egress only

    def __init__(self, *, release: str | None = None, prefix: str | None = None) -> None:
        s = get_settings()
        env_release = getattr(s, "overture_release", None) or _DEFAULT_RELEASE
        env_prefix = getattr(s, "overture_s3_prefix", None)
        self.release = release or env_release
        self.prefix = prefix or env_prefix or _PLACES_URL_TPL.format(release=self.release)

    def enabled(self) -> bool:
        try:
            import duckdb  # noqa: F401
        except ImportError:
            return False
        return True

    async def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        if not self.enabled():
            return
        if query.lat is None or query.lng is None:
            logger.info("overture.skip_no_geo")
            return
        radius_km = query.radius_km or 10.0
        minx, miny, maxx, maxy = _bbox_from_radius(query.lat, query.lng, radius_km)
        leaf_cats = _trade_to_overture_taxonomy(query.trade)

        # Struct-path references must go through a CTE — DuckDB otherwise
        # reads `foo.bar` in a WHERE as table.column, not struct.field.
        where = [
            "bbox_xmin >= ?",
            "bbox_xmax <= ?",
            "bbox_ymin >= ?",
            "bbox_ymax <= ?",
            "name IS NOT NULL",
        ]
        params: list[Any] = [minx, maxx, miny, maxy]
        if leaf_cats:
            or_clauses = " OR ".join(["primary_cat = ?"] * len(leaf_cats))
            where.append(f"({or_clauses})")
            params.extend(leaf_cats)
        params.append(min(query.limit or 500, 1000))

        sql = f"""
            WITH src AS (
                SELECT
                    id,
                    struct_extract(names, 'primary')            AS name,
                    struct_extract(taxonomy, 'primary')         AS primary_cat,
                    struct_extract(taxonomy, 'alternates')      AS alt_cats,
                    phones,
                    websites,
                    emails,
                    addresses,
                    operating_status,
                    struct_extract(bbox, 'xmin')    AS bbox_xmin,
                    struct_extract(bbox, 'xmax')    AS bbox_xmax,
                    struct_extract(bbox, 'ymin')    AS bbox_ymin,
                    struct_extract(bbox, 'ymax')    AS bbox_ymax,
                    confidence
                FROM read_parquet('{self.prefix}', hive_partitioning=1)
            )
            SELECT
                id, name, primary_cat, alt_cats,
                phones, websites, emails, addresses, operating_status,
                bbox_xmin AS lng, bbox_ymin AS lat, confidence
            FROM src
            WHERE {' AND '.join(where)}
            LIMIT ?
        """

        try:
            rows = await asyncio.to_thread(_duckdb_query, sql, params)
        except Exception as e:
            logger.warning("overture.query_failed", error=str(e))
            return

        logger.info("overture.fetched", count=len(rows))
        for row in rows:
            addrs = row.get("addresses") or []
            first_addr = addrs[0] if isinstance(addrs, list) and addrs else {}
            payload = {
                "name": row.get("name"),
                "phone": _extract_phone(row),
                "website": _extract_website(row),
                "categories": _extract_categories(row),
                "addr_street": first_addr.get("freeform") if isinstance(first_addr, dict) else None,
                "addr_locality": first_addr.get("locality") if isinstance(first_addr, dict) else None,
                "addr_region": first_addr.get("region") if isinstance(first_addr, dict) else None,
                "addr_postcode": first_addr.get("postcode") if isinstance(first_addr, dict) else None,
                "lat": row.get("lat"),
                "lng": row.get("lng"),
                "confidence": row.get("confidence"),
            }
            yield SourceRecord(
                id=new_id(),
                source=self.source_id,
                external_id=str(row.get("id") or new_id()),
                payload=payload,
            )

    async def probe(self) -> str:
        try:
            import duckdb  # noqa: F401
        except ImportError:
            return "down"
        return "healthy"
