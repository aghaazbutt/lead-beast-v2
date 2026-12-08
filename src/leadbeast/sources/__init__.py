"""M2 Source hub — adapters for S01–S47.

Only automated adapters are importable at startup. Manual-only sources create
research tasks (see sources/manual_directory.py) rather than scraping.
"""

from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord
from leadbeast.sources.overpass import OverpassSource

__all__ = ["BaseSource", "OverpassSource", "SourceQuery", "SourceRecord"]
