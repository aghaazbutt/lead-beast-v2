"""Detector SDK base — Dev Spec §9.

Every detector subclasses `Detector`, declares its contract, and returns
EvidenceEvents from `run`. The SDK guarantees:
- Timeout/error -> emit `unknown` events, never silence.
- The event's `detector` + `detector_version` fields are set automatically.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from leadbeast.core.clock import now
from leadbeast.core.logging import get_logger
from leadbeast.domain.enums import ConfidenceLevel, EvidenceState
from leadbeast.domain.evidence import EvidenceEvent

logger = get_logger(__name__)


@dataclass
class DetectorContext:
    """Per-business context passed to run()."""

    business_id: UUID
    name: str
    domain: str | None = None
    website: str | None = None
    phone_e164: str | None = None
    address: dict[str, Any] | None = None
    trade: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class DetectorResult:
    """Return value of a detector run — a list of EvidenceEvents + cost cents."""

    events: list[EvidenceEvent] = field(default_factory=list)
    cost_cents: int = 0
    error: str | None = None


class Detector(ABC):
    """Base class every detector implements."""

    # --- Contract metadata (Dev Spec §9) ------------------------------------
    name: str = ""
    version: str = "0"
    produces: tuple[str, ...] = ()  # signal names this detector emits
    needs_render: bool = False  # True -> dispatcher uses Playwright
    cost_cents: int = 0  # 0 for free sources
    window_days: int = 30  # default freshness window

    # ------------------------------------------------------------------------
    @abstractmethod
    async def run(self, ctx: DetectorContext) -> DetectorResult:
        """Produce EvidenceEvents for the given business."""

    # Convenience constructors used by implementations -----------------------
    def ev(
        self,
        ctx: DetectorContext,
        *,
        signal: str,
        state: EvidenceState,
        value: dict[str, Any] | None = None,
        source: str,
        source_url: str | None = None,
        span: str | None = None,
        confidence: ConfidenceLevel = "medium",
    ) -> EvidenceEvent:
        """Build a single EvidenceEvent with detector metadata filled in."""
        if signal not in self.produces:
            raise ValueError(
                f"Detector {self.name} emitted {signal!r} but only declared produces={self.produces}"
            )
        return EvidenceEvent(
            business_id=ctx.business_id,
            signal=signal,
            state=state,
            value=value,
            source=source,
            source_url=source_url,
            span=span,
            observed_at=now(),
            detector=self.name,
            detector_version=self.version,
            confidence=confidence,
        )

    def unknown(self, ctx: DetectorContext, signal: str, reason: str = "") -> EvidenceEvent:
        """Shorthand: emit `unknown` when the detector cannot look (timeout / block / parse fail)."""
        return self.ev(
            ctx,
            signal=signal,
            state="unknown",
            source="rule",
            value={"reason": reason} if reason else None,
            confidence="low",
        )
