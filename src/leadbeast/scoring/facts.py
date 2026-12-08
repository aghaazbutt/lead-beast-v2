"""Facts — the input to score(facts, pack).

Facts is a frozen dict-like adapter over `Resolved` fold results plus optional
Problem Library + pressure data. The scoring engine only reads what the pack
asks for.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from leadbeast.domain.evidence import Resolved


@dataclass(frozen=True)
class Facts:
    """Per-business facts assembled before scoring."""

    business_id: Any
    resolved: dict[str, Resolved] = field(default_factory=dict)
    vitality_signals_present: int = 0
    service_fit: float = 100.0  # 0..100; evaluated by M7 intel
    winnability: float = 100.0  # 0..100
    has_usable_contact: bool = True
    # §19.5 problem strength per problem id
    problem_strengths: dict[str, float] = field(default_factory=dict)
    # §19.5 pressure index 0..100
    pressure_index: float = 0.0
    # §26.2 pack-config gate inputs
    is_franchise: bool | None = None
    google_rating: float | None = None
    review_count: int | None = None
    licence_active: bool | None = None

    # Convenience accessors ----------------------------------------------------
    def state(self, signal: str) -> str:
        r = self.resolved.get(signal)
        return r.state if r else "unknown"

    def confidence(self, signal: str) -> str:
        r = self.resolved.get(signal)
        return r.confidence if r else "low"

    def is_yes(self, signal: str) -> bool:
        return self.state(signal) == "observed_yes"

    def is_no(self, signal: str) -> bool:
        return self.state(signal) == "observed_no"

    def is_unknown(self, signal: str) -> bool:
        return self.state(signal) in ("unknown", "stale")

    def low(self, signal: str) -> bool:
        return self.state(signal) in ("not_detected", "observed_no")
