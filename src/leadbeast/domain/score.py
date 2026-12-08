"""ScoreResult + GateResult + Reason — the pure output of scoring/engine.py.

Dev Spec §10 — immutable snapshots, reproducible from evidence.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from leadbeast.domain.enums import ConfidenceLevel, GapType, PriorityClass


class GateResult(BaseModel):
    """One pass/fail gate (vitality, service_fit, winnability, deliverability)."""

    model_config = ConfigDict(frozen=True)

    gate: Literal["vitality", "service_fit", "winnability", "deliverability"]
    passed: bool
    value: float | None = None
    threshold: float | None = None
    reason: str | None = None


class Reason(BaseModel):
    """Top positive or negative contributor to the score.

    Cites the `EvidenceEvent` ids the UI displays next to the component.
    """

    model_config = ConfigDict(frozen=True)

    part: Literal["need", "ability", "timing", "reach"]
    direction: Literal["positive", "negative"]
    signal: str
    weight: float
    value: float
    confidence: ConfidenceLevel
    evidence_ids: list[UUID] = Field(default_factory=list)


class ScoreResult(BaseModel):
    """Pure output of score(facts, pack). Written as a score_snapshot row."""

    model_config = ConfigDict(frozen=True)

    business_id: UUID
    campaign_id: UUID
    pack_version: str
    need: float = Field(ge=0.0)
    ability: float = Field(ge=0.0)
    timing: float = Field(ge=0.0)
    reach: float = Field(ge=0.0)
    coverage: dict[str, float]  # {"need": 0.71, "ability": 0.64, ...}
    confidence: ConfidenceLevel
    total: float = Field(ge=0.0, le=100.0)
    cls: PriorityClass
    gates: list[GateResult] = Field(default_factory=list)
    reasons: list[Reason] = Field(default_factory=list)
    gap_types: set[GapType] = Field(default_factory=set)  # a business can carry more than one
    model_version: str = "rule-v1"
