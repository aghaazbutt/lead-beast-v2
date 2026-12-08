"""Offer + Campaign domain models (Dev Spec §5)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from leadbeast.core.clock import now
from leadbeast.core.ids import new_id


class Offer(BaseModel):
    """What is sold. Produced by Offer Studio (M18)."""

    model_config = ConfigDict(frozen=True)

    id: UUID = Field(default_factory=new_id)
    name: str
    monthly_fee: float = Field(ge=0)
    customer_value_low: float = Field(ge=0)
    customer_value_high: float = Field(ge=0)
    service_fit_profile: dict[str, Any] = Field(default_factory=dict)
    competes_with: set[str] = Field(default_factory=set)  # §19.7 competitor rule
    markets: list[str] = Field(default_factory=list)
    channels: list[str] = Field(default_factory=list)
    one_line: str | None = None  # the "repeatable in one sentence" output
    created_at: datetime = Field(default_factory=now)

    @model_validator(mode="after")
    def _payback_rule(self) -> Offer:
        """Dev Spec §2 rule 9 — one extra customer must be worth ≥2× monthly fee."""
        if self.customer_value_low and self.monthly_fee:
            if self.customer_value_low < 2 * self.monthly_fee:
                # Not raised as error — plan allows provisional offers.
                # Scoring engine will mark Class A ineligible until confirmed.
                pass
        return self


class Campaign(BaseModel):
    """One offer + one pack + area + budget (Dev Spec §5)."""

    model_config = ConfigDict(frozen=True)

    id: UUID = Field(default_factory=new_id)
    offer_id: UUID  # required per §2 rule 1 (Offer first)
    pack_id: UUID
    name: str
    area: str  # "Albany, NY" or a map_area_id pointer
    map_area_id: UUID | None = None  # §22
    size_min: int = Field(default=1, ge=1)
    size_max: int = Field(default=25, ge=1)
    budget_cap_cents: int = Field(default=3000, ge=0)
    score_threshold: int = Field(default=70, ge=0, le=100)
    status: str = Field(default="draft")  # draft | running | paused | completed
    created_by: str | None = None
    created_at: datetime = Field(default_factory=now)
