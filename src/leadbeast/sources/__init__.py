"""M2 Source hub — adapters for S01–S47.

Only automated adapters are importable at startup. Manual-only sources create
research tasks (see sources/manual_directory.py) rather than scraping.
"""

from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord
from leadbeast.sources.company_site import CompanySiteSource
from leadbeast.sources.crt_sh import CrtShSource
from leadbeast.sources.google_news import GoogleNewsSource
from leadbeast.sources.google_places import GooglePlacesSource, fetch_with_cache
from leadbeast.sources.manual_directory import ManualDirectoryAdapter, known_manual_sources
from leadbeast.sources.overpass import OverpassSource
from leadbeast.sources.pagespeed import PageSpeedSource
from leadbeast.sources.sam_gov import SamEntitiesSource, SamOpportunitiesSource
from leadbeast.sources.sec_edgar import SecEdgarSource
from leadbeast.sources.ssl_labs import SSLLabsSource
from leadbeast.sources.usaspending import UsaSpendingSource
from leadbeast.sources.wayback import WaybackSource

# Registry of all source adapters keyed by their S-id.
SOURCE_ADAPTERS: dict[str, type[BaseSource]] = {
    "S10": OverpassSource,
    "S19": SamEntitiesSource,
    "S20": SamOpportunitiesSource,
    "S21": UsaSpendingSource,
    "S22": SecEdgarSource,
    "S30": GoogleNewsSource,
    "S37": PageSpeedSource,
    "S39": SSLLabsSource,
    "S40": CrtShSource,
    "S41": WaybackSource,
    "S42": CompanySiteSource,
}


def get_adapter(source_id: str) -> type[BaseSource] | None:
    """Look up a source adapter class by its S-id."""
    return SOURCE_ADAPTERS.get(source_id)


__all__ = [
    "SOURCE_ADAPTERS",
    "BaseSource",
    "CompanySiteSource",
    "CrtShSource",
    "GoogleNewsSource",
    "GooglePlacesSource",
    "ManualDirectoryAdapter",
    "OverpassSource",
    "PageSpeedSource",
    "SSLLabsSource",
    "SamEntitiesSource",
    "SamOpportunitiesSource",
    "SecEdgarSource",
    "SourceQuery",
    "SourceRecord",
    "UsaSpendingSource",
    "WaybackSource",
    "fetch_with_cache",
    "get_adapter",
    "known_manual_sources",
]
