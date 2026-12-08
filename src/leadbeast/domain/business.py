"""Business + Contact domain models per Dev Spec §5."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from leadbeast.core.ids import new_id
from leadbeast.domain.enums import LeadStatus, OperatingStyle, SizeBand


class Business(BaseModel):
    """One resolved real-world business. Snapshot — not a mutable row object."""

    model_config = ConfigDict(frozen=True)

    id: UUID = Field(default_factory=new_id)
    canonical_name: str
    phone_e164: str | None = None
    domain: str | None = None
    address: dict[str, Any] | None = None  # jsonb: street, city, state, zip
    geo: dict[str, float] | None = None  # {lat, lng}
    trade: str | None = None
    size_band: SizeBand = "unknown"
    operating_style: OperatingStyle = "unknown"
    status: LeadStatus = "needs_review"

    # §26 qualification-gate fields
    is_franchise: bool | None = None
    google_rating: float | None = Field(default=None, ge=0.0, le=5.0)
    review_count: int | None = Field(default=None, ge=0)

    # §22 map pin
    lat: float | None = None
    lng: float | None = None
    geocoded_at: datetime | None = None


class Contact(BaseModel):
    """Person or role at a business (M5)."""

    model_config = ConfigDict(frozen=True)

    id: UUID = Field(default_factory=new_id)
    business_id: UUID
    name: str | None = None
    role: str | None = None
    email: EmailStr | None = None
    phone_e164: str | None = None
    channel_pref: str | None = None  # "email" | "phone" | "sms" | "whatsapp"
    contact_type: str  # "business" | "role" | "personal"
    confidence: float = Field(ge=0.0, le=1.0)
    verified_at: datetime | None = None
    source_url: str | None = None
