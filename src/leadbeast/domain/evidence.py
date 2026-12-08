"""EvidenceEvent — the append-only observation record (Dev Spec §5 + §6).

- `state` is one of the 8 literal values enforced by DB CHECK
- `span` required when `source == 'rule'` or state != 'inferred' is false,
  i.e. an AI-inferred fact MUST carry a quoted substring
- `supersedes_id` chains corrections instead of mutating
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

from leadbeast.core.clock import now
from leadbeast.core.ids import new_id
from leadbeast.domain.enums import ConfidenceLevel, EvidenceState


class EvidenceEvent(BaseModel):
    """Immutable row in the evidence_event table."""

    model_config = ConfigDict(frozen=True)

    id: UUID = Field(default_factory=new_id)
    business_id: UUID
    signal: str
    state: EvidenceState
    value: dict[str, Any] | None = None
    source: str  # e.g. "overpass", "pagespeed", "rule", "manual", "ai:groq"
    source_url: HttpUrl | str | None = None
    span: str | None = None  # quoted text for AI-extracted values
    observed_at: datetime = Field(default_factory=now)
    detector: str
    detector_version: str
    confidence: ConfidenceLevel = "medium"
    supersedes_id: UUID | None = None

    @model_validator(mode="after")
    def _enforce_cited_extraction(self) -> EvidenceEvent:
        """§2 rule 12 — AI-inferred facts must have a quoted span."""
        if self.state == "inferred" and self.source != "rule" and not self.span:
            raise ValueError(
                "state='inferred' requires a `span` (quoted substring) "
                "unless source='rule'. See Dev Spec §2 rule 12."
            )
        return self


class Resolved(BaseModel):
    """Result of folding a sequence of EvidenceEvents for one (business, signal).

    Dev Spec §6 — the current picture is a fold over the events, not a snapshot.
    """

    model_config = ConfigDict(frozen=True)

    business_id: UUID
    signal: str
    state: EvidenceState
    value: dict[str, Any] | None = None
    source: str
    source_url: str | None = None
    span: str | None = None
    observed_at: datetime
    detector: str
    detector_version: str
    confidence: ConfidenceLevel = "medium"

    @classmethod
    def from_event(cls, e: EvidenceEvent) -> Resolved:
        return cls(
            business_id=e.business_id,
            signal=e.signal,
            state=e.state,
            value=e.value,
            source=e.source,
            source_url=str(e.source_url) if e.source_url else None,
            span=e.span,
            observed_at=e.observed_at,
            detector=e.detector,
            detector_version=e.detector_version,
            confidence=e.confidence,
        )

    @classmethod
    def stale(cls, *, latest: EvidenceEvent | None) -> Resolved:
        """No fresh evidence — fold result is `stale`, scored as missing coverage."""
        if latest is None:
            # No events at all for this (business, signal)
            return cls(
                business_id=UUID(int=0),
                signal="",
                state="unknown",
                source="rule",
                observed_at=now(),
                detector="fold",
                detector_version="0",
            )
        return cls(
            business_id=latest.business_id,
            signal=latest.signal,
            state="stale",
            value=latest.value,
            source=latest.source,
            source_url=str(latest.source_url) if latest.source_url else None,
            span=latest.span,
            observed_at=latest.observed_at,
            detector=latest.detector,
            detector_version=latest.detector_version,
            confidence="low",
        )

    @classmethod
    def conflicting(cls, decisive: list[EvidenceEvent]) -> Resolved:
        """Two or more sources disagree — business goes to Review."""
        latest = max(decisive, key=lambda e: e.observed_at)
        return cls(
            business_id=latest.business_id,
            signal=latest.signal,
            state="conflicting",
            value=None,
            source="multiple",
            observed_at=latest.observed_at,
            detector="fold",
            detector_version="0",
        )
