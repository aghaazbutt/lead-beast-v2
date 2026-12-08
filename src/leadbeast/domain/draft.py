"""Draft, approval, and outcome records (Dev Spec §5)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from leadbeast.core.clock import now
from leadbeast.core.ids import new_id
from leadbeast.domain.enums import DraftStatus


class OutreachDraft(BaseModel):
    """Proposed message, approval-gated. In this ship status never becomes `sent`."""

    model_config = ConfigDict(frozen=True)

    id: UUID = Field(default_factory=new_id)
    business_id: UUID
    campaign_id: UUID
    channel: str  # "email" | "phone" | "sms" | "whatsapp" — drafts only, no actual send
    subject: str | None = None
    body: str
    cited_evidence_ids: list[UUID] = Field(default_factory=list)
    status: DraftStatus = "draft"
    created_at: datetime = Field(default_factory=now)


ApprovalDecisionLiteral = Literal["approve", "reject", "edit"]


class ApprovalDecision(BaseModel):
    """Recorded human decision on a draft."""

    model_config = ConfigDict(frozen=True)

    id: UUID = Field(default_factory=new_id)
    draft_id: UUID
    user_id: str
    decision: ApprovalDecisionLiteral
    edited_body: str | None = None
    decided_at: datetime = Field(default_factory=now)


OutcomeResult = Literal["won", "lost", "no_reply", "replied", "ignored"]


class Outcome(BaseModel):
    """Lead outcome with reason (Dev Spec §5 + §24.5)."""

    model_config = ConfigDict(frozen=True)

    id: UUID = Field(default_factory=new_id)
    business_id: UUID
    campaign_id: UUID
    result: OutcomeResult
    reason_code: str
    value_cents: int = Field(default=0)
    at: datetime = Field(default_factory=now)
