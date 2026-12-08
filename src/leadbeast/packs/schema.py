"""PackSpec — strict Pydantic validator for ICP pack YAML files.

Mirrors Dev Spec §5 `pack.spec jsonb` + §15.2 pack rules + §19.2 Problem Library.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from leadbeast.domain.enums import ProblemKind


class SignalWeight(BaseModel):
    """One scoring signal mapped to a part with its weight and value map."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    signal: str
    weight: float = Field(ge=0.0)
    polarity: Literal["supports", "contradicts"] = "supports"
    # state → severity (0..1)
    value_map: dict[str, float] = Field(default_factory=dict)


class GateConfig(BaseModel):
    """Per-gate thresholds and optional pack switches (§26.2)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    vitality_min_signals: int = 1
    service_fit_min: float = 60.0
    winnability_min: float = 40.0

    # §26.2 optional Fit-gate checks
    gate_franchise: bool = False
    gate_license: bool = False
    gate_review_count: bool = False
    min_review_count: int = 20
    gate_rating: bool = False
    min_rating: float = 3.5


class PartWeights(BaseModel):
    """Four-part score max per Dev Spec §10 (defaults 40/30/10/20)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    need: float = Field(default=40.0, ge=0.0, le=100.0)
    ability: float = Field(default=30.0, ge=0.0, le=100.0)
    timing: float = Field(default=10.0, ge=0.0, le=100.0)
    reach: float = Field(default=20.0, ge=0.0, le=100.0)

    @model_validator(mode="after")
    def _sum_is_100(self) -> PartWeights:
        total = self.need + self.ability + self.timing + self.reach
        if abs(total - 100.0) > 0.01:
            raise ValueError(f"Part weights must sum to 100, got {total}")
        return self


class ProblemSymptomSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    signal: str
    weight: float = Field(default=1.0, ge=0.0)
    polarity: Literal["supports", "contradicts"] = "supports"


class ProblemSpec(BaseModel):
    """One problem from the Problem Library (§19.2)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    areas: list[str]
    kind: ProblemKind
    half_life_days: int | None = None
    min_evidence: int = 1
    use_in_message: bool = False
    symptoms: list[ProblemSymptomSpec]

    @model_validator(mode="after")
    def _acute_needs_half_life(self) -> ProblemSpec:
        if self.kind == "acute" and self.half_life_days is None:
            raise ValueError(f"problem {self.id}: acute requires half_life_days")
        return self


class PressureTriggerSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    weight: float = Field(ge=0.0)
    half_life_days: int = Field(gt=0)


class PressureSpec(BaseModel):
    """§19.7 — pressure config inside a pack."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    use_in_message: bool = False
    financial_strain: Literal["off", "review_only", "ability_only"] = "off"
    triggers: list[PressureTriggerSpec] = Field(default_factory=list)


class PackSpec(BaseModel):
    """Loaded ICP pack. Equivalent to `pack.spec` jsonb row."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    version: str
    weights: PartWeights = Field(default_factory=PartWeights)
    gates: GateConfig = Field(default_factory=GateConfig)
    size_min: int = 1
    size_max: int = 25
    need: list[SignalWeight] = Field(default_factory=list)
    ability: list[SignalWeight] = Field(default_factory=list)
    timing: list[SignalWeight] = Field(default_factory=list)
    reach: list[SignalWeight] = Field(default_factory=list)
    problems: list[ProblemSpec] = Field(default_factory=list)
    pressure: PressureSpec = Field(default_factory=PressureSpec)
    # §30 agency readiness — list of signal names the pack scores
    agency_signals_enabled: list[str] = Field(default_factory=list)
    # §26 — optional gate switches live inside GateConfig
    # §28 AEO — off by default
    ai_mention_check_enabled: bool = False
    ai_engines_enabled: list[str] = Field(default_factory=list)
    # §30.5 — backlink check off by default
    backlink_check_enabled: bool = False
    # Metadata
    description: str | None = None
    tags: list[str] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)

    def all_signals(self) -> list[SignalWeight]:
        return [*self.need, *self.ability, *self.timing, *self.reach]
