"""Shared source-adapter base classes + SourceRecord.

Every source adapter per Dev Spec §12:
- declares its `source_id` (S01–S47) and cost per unit
- implements `fetch(query) -> AsyncIterator[SourceRecord]`
- implements `probe() -> Status` for M22 health
- records VCR fixtures so tests never hit the live network
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from leadbeast.core.clock import now
from leadbeast.core.ids import new_id


class SourceRecord(BaseModel):
    """Raw record from a source — never mutated after write."""

    model_config = ConfigDict(frozen=True)

    id: UUID = Field(default_factory=new_id)
    source: str  # S09, S10, ...
    external_id: str
    fetched_at: datetime = Field(default_factory=now)
    payload: dict[str, Any]
    business_id: UUID | None = None  # set after identity resolution


class SourceQuery(BaseModel):
    """Common query inputs. Specific sources may subclass or ignore fields."""

    model_config = ConfigDict(frozen=True)

    area: str | None = None
    lat: float | None = None
    lng: float | None = None
    radius_km: float | None = None
    categories: list[str] = Field(default_factory=list)
    trade: str | None = None
    limit: int = 500


class BaseSource(ABC):
    """Mixin for source adapters — provides consistent name, cost, health."""

    source_id: str = ""
    cost_per_unit_cents: float = 0.0
    name: str = ""

    @abstractmethod
    def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        """Yield SourceRecords for the query."""
        raise NotImplementedError

    async def probe(self) -> str:  # "healthy" | "degraded" | "down" | "unknown"
        """Default: assume healthy. Specific adapters override."""
        return "healthy"
