"""SQLAlchemy 2 typed models — Dev Spec §5 DDL.

All PKs UUIDv7 defaulting via `core.ids.new_id`. Every table carries `created_at`;
mutable tables carry `updated_at`. jsonb is used for evidence payloads and
pack specs.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from geoalchemy2 import Geography
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
)

from leadbeast.core.clock import now
from leadbeast.core.ids import new_id


class Base(DeclarativeBase):
    """Shared declarative base."""


# ---------------------------------------------------------------- Source registry
class SourceRegistry(Base):
    __tablename__ = "source_registry"

    source_id: Mapped[str] = mapped_column(String(10), primary_key=True)  # e.g. S09
    name: Mapped[str] = mapped_column(String(200))
    base_url: Mapped[str] = mapped_column(String(500))
    url_template: Mapped[str | None] = mapped_column(String(500), nullable=True)
    country_scope: Mapped[str] = mapped_column(String(50), default="US")
    categories: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    access_mode: Mapped[str] = mapped_column(String(30))  # free / free_tier / manual / authorized_api / restricted
    automation_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    auth_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    terms_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    rate_limit: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    policy_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    permitted_fields: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_reviewed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


# ---------------------------------------------------------------- Packs & offers
class Pack(Base):
    __tablename__ = "pack"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    version: Mapped[str] = mapped_column(String(50))
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)

    __table_args__ = (UniqueConstraint("name", "version", name="uq_pack_name_version"),)


class Offer(Base):
    __tablename__ = "offer"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    monthly_fee: Mapped[float] = mapped_column(Numeric(10, 2))
    customer_value_low: Mapped[float] = mapped_column(Numeric(10, 2))
    customer_value_high: Mapped[float] = mapped_column(Numeric(10, 2))
    service_fit_profile: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    competes_with: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    markets: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    channels: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    one_line: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class Campaign(Base):
    __tablename__ = "campaign"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    offer_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("offer.id"))
    pack_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("pack.id"))
    name: Mapped[str] = mapped_column(String(200))
    area: Mapped[str] = mapped_column(String(200))
    map_area_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("map_area.id"), nullable=True
    )
    size_min: Mapped[int] = mapped_column(Integer, default=1)
    size_max: Mapped[int] = mapped_column(Integer, default=25)
    budget_cap_cents: Mapped[int] = mapped_column(BigInteger, default=3000)
    score_threshold: Mapped[int] = mapped_column(Integer, default=70)
    status: Mapped[str] = mapped_column(String(30), default="draft")
    created_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now, onupdate=now)


# ---------------------------------------------------------------- Business + evidence
class Business(Base):
    __tablename__ = "business"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    canonical_name: Mapped[str] = mapped_column(String(300))
    phone_e164: Mapped[str | None] = mapped_column(String(20), index=True, nullable=True)
    domain: Mapped[str | None] = mapped_column(String(300), index=True, nullable=True)
    # Phase 2.1 precision gate: tracks WHO vouched for the current domain.
    #   'operator'       → human pasted + confirmed it
    #   'source_payload' → came in directly from Overture/OSM/CSV
    #   'merge_backfill' → copied in from a newer SourceRecord during merge
    #   NULL             → auto-discovered by WebsiteDiscovery / YelpBbbDiscovery
    #                      / GoogleFetch — pending operator OK
    # Draft generator, dialer heat, and the PDF report all treat NULL as
    # "do not cite as authoritative" so a wrong guess never becomes the
    # business's identity until a human has eyeballed it.
    domain_confirmed_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    address: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    trade: Mapped[str | None] = mapped_column(String(100), nullable=True)
    size_band: Mapped[str] = mapped_column(String(30), default="unknown")
    operating_style: Mapped[str] = mapped_column(String(30), default="unknown")
    status: Mapped[str] = mapped_column(String(30), default="needs_review")

    # §26 qualification gates
    is_franchise: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    google_rating: Mapped[float | None] = mapped_column(Numeric(3, 2), nullable=True)
    review_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    schema_presence: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    # §22 map pin
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    geocoded_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    geom: Mapped[Any | None] = mapped_column(Geography(geometry_type="POINT", srid=4326), nullable=True)

    # §27 call history (shipping as JSONB array, no separate table for v1)
    call_history: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)

    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now, onupdate=now)

    # geoalchemy2 Geography(spatial_index=True) auto-creates idx_business_geom


class SourceRecord(Base):
    __tablename__ = "source_record"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    source: Mapped[str] = mapped_column(String(50), index=True)  # S09, S10, ...
    external_id: Mapped[str] = mapped_column(String(300), index=True)
    fetched_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    business_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("business.id"), nullable=True, index=True
    )
    campaign_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("campaign.id"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)

    __table_args__ = (UniqueConstraint("source", "external_id", name="uq_source_external"),)


class IdentityLink(Base):
    __tablename__ = "identity_link"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"))
    source_record_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("source_record.id")
    )
    match_score: Mapped[float] = mapped_column(Float)
    rule: Mapped[str] = mapped_column(String(50))
    merged_by: Mapped[str] = mapped_column(String(100), default="auto")
    undone_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class EvidenceEventModel(Base):
    """Append-only evidence ledger (Dev Spec §5 + §6)."""

    __tablename__ = "evidence_event"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("business.id"), index=True
    )
    signal: Mapped[str] = mapped_column(String(100), index=True)
    state: Mapped[str] = mapped_column(String(30))
    value: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    source: Mapped[str] = mapped_column(String(100))
    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    span: Mapped[str | None] = mapped_column(Text, nullable=True)
    observed_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), index=True)
    detector: Mapped[str] = mapped_column(String(100))
    detector_version: Mapped[str] = mapped_column(String(20))
    confidence: Mapped[str] = mapped_column(String(10), default="medium")
    supersedes_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("evidence_event.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)

    __table_args__ = (
        CheckConstraint(
            "state IN ('observed_yes','observed_no','not_detected','unknown',"
            "'conflicting','inferred','manually_verified','stale')",
            name="evidence_state_enum",
        ),
        # Dev Spec §2 rule 12: inferred must carry span or come from a rule
        CheckConstraint(
            "state <> 'inferred' OR span IS NOT NULL OR source = 'rule'",
            name="inferred_requires_span",
        ),
        Index("idx_evidence_business_signal_time", "business_id", "signal", "observed_at"),
    )


class DetectorRun(Base):
    __tablename__ = "detector_run"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"))
    detector: Mapped[str] = mapped_column(String(100))
    version: Mapped[str] = mapped_column(String(20))
    started_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    ended_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    cost_cents: Mapped[int] = mapped_column(Integer, default=0)


# ---------------------------------------------------------------- Scoring
class ScoreSnapshot(Base):
    __tablename__ = "score_snapshot"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"))
    campaign_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("campaign.id"))
    pack_version: Mapped[str] = mapped_column(String(50))
    need: Mapped[float] = mapped_column(Numeric(5, 2))
    ability: Mapped[float] = mapped_column(Numeric(5, 2))
    timing: Mapped[float] = mapped_column(Numeric(5, 2))
    reach: Mapped[float] = mapped_column(Numeric(5, 2))
    coverage: Mapped[dict[str, float]] = mapped_column(JSONB)
    confidence: Mapped[str] = mapped_column(String(10))
    total: Mapped[float] = mapped_column(Numeric(5, 2))
    cls: Mapped[str] = mapped_column(String(10))
    reasons: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    gap_types: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    model_version: Mapped[str] = mapped_column(String(50), default="rule-v1")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)

    __table_args__ = (
        CheckConstraint("cls IN ('A','B','C','D','review')", name="score_cls_enum"),
        CheckConstraint(
            "confidence IN ('high','medium','low')", name="score_confidence_enum"
        ),
    )


class GateResultModel(Base):
    __tablename__ = "gate_result"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    snapshot_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("score_snapshot.id")
    )
    gate: Mapped[str] = mapped_column(String(30))
    passed: Mapped[bool] = mapped_column(Boolean)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    reason: Mapped[str | None] = mapped_column(String(100), nullable=True)


# ---------------------------------------------------------------- Contact / draft / approval / outcome
class Contact(Base):
    __tablename__ = "contact"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"))
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    role: Mapped[str | None] = mapped_column(String(100), nullable=True)
    email: Mapped[str | None] = mapped_column(String(300), nullable=True)
    phone_e164: Mapped[str | None] = mapped_column(String(20), nullable=True)
    channel_pref: Mapped[str | None] = mapped_column(String(20), nullable=True)
    contact_type: Mapped[str] = mapped_column(String(20))
    confidence: Mapped[float] = mapped_column(Float)
    verified_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class ContactCheck(Base):
    __tablename__ = "contact_check"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    contact_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("contact.id"))
    kind: Mapped[str] = mapped_column(String(30))  # syntax | mx | smtp_soft | phone_type
    result: Mapped[str] = mapped_column(String(30))
    checked_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class Audit(Base):
    __tablename__ = "audit"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"))
    snapshot_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("score_snapshot.id")
    )
    findings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    peer_set: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    payback: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    report_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class OutreachDraftModel(Base):
    __tablename__ = "outreach_draft"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"))
    campaign_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("campaign.id"))
    channel: Mapped[str] = mapped_column(String(30))
    subject: Mapped[str | None] = mapped_column(String(500), nullable=True)
    body: Mapped[str] = mapped_column(Text)
    cited_evidence_ids: Mapped[list[UUID]] = mapped_column(ARRAY(PGUUID(as_uuid=True)), default=list)
    status: Mapped[str] = mapped_column(String(30), default="draft")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)

    __table_args__ = (
        CheckConstraint(
            "status IN ('draft','approved','rejected','sent')", name="draft_status_enum"
        ),
    )


class Approval(Base):
    __tablename__ = "approval"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    draft_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("outreach_draft.id"))
    user_id: Mapped[str] = mapped_column(String(100))
    decision: Mapped[str] = mapped_column(String(20))
    edited_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class Outcome(Base):
    __tablename__ = "outcome"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"))
    campaign_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("campaign.id"))
    result: Mapped[str] = mapped_column(String(20))
    reason_code: Mapped[str] = mapped_column(String(100))
    value_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class CustomerRecord(Base):
    """M11 — won leads become customers here.

    Created when an Outcome row is written with result='won'. Minimal fields
    for now (status + monthly_fee + notes); full RFM / expansion comes later.
    """
    __tablename__ = "customer_record"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"), unique=True)
    offer_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), ForeignKey("offer.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="active")  # active | paused | churned
    monthly_fee: Mapped[float | None] = mapped_column(Float, nullable=True)
    started_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class CallLog(Base):
    """One row per manual call the operator makes from the dialer board.

    LeadBeast does not dial — the operator calls from their own phone. This
    log captures what happened so the next call picks up where the last left off.
    """
    __tablename__ = "call_log"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"))
    contact_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), ForeignKey("contact.id"), nullable=True)
    draft_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), ForeignKey("outreach_draft.id"), nullable=True)
    user_id: Mapped[str] = mapped_column(String(100), default="web_user")
    # connected | voicemail | no_answer | wrong_number | not_interested | interested | followup | do_not_contact
    outcome: Mapped[str] = mapped_column(String(32))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_sec: Mapped[int] = mapped_column(Integer, default=0)
    called_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class CrmSync(Base):
    __tablename__ = "crm_sync"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"))
    crm: Mapped[str] = mapped_column(String(30))
    crm_id: Mapped[str] = mapped_column(String(100), index=True)
    last_synced_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    hash: Mapped[str] = mapped_column(String(100))


# ---------------------------------------------------------------- Connector + cost
class Connector(Base):
    __tablename__ = "connector"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(30))  # source / enrichment / crm / channel / ai
    name: Mapped[str] = mapped_column(String(100), unique=True)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    monthly_cap_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class ConnectorHealth(Base):
    __tablename__ = "connector_health"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    connector_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("connector.id"))
    checked_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    status: Mapped[str] = mapped_column(String(20))
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class CostLedger(Base):
    __tablename__ = "cost_ledger"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    connector_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("connector.id"))
    run_id: Mapped[str] = mapped_column(String(100), index=True)
    units: Mapped[int] = mapped_column(Integer, default=1)
    cents: Mapped[int] = mapped_column(Integer, default=0)
    at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class OpportunityHide(Base):
    """Hide a lead from the Opportunities list (Dev Spec v1.4 §7.1)."""
    __tablename__ = "opportunity_hide"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"), index=True)
    reason: Mapped[str] = mapped_column(String(30))  # not_a_fit | already_client | duplicate
    by_user: Mapped[str] = mapped_column(String(100), default="web_user")
    hidden_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    restored_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)

    __table_args__ = (CheckConstraint("reason IN ('not_a_fit','already_client','duplicate')"),)


class ReplyEvent(Base):
    """A reply recorded by the operator on a Business 360 lead (v1.4 §7.2 + §8.4.11)."""
    __tablename__ = "reply_event"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"), index=True)
    label: Mapped[str] = mapped_column(String(30))  # interested | not_now | wrong_person | unsubscribe
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class Handoff(Base):
    """A hand-off to EspoCRM (or export file fallback) per v1.4 §4 handoffs table."""
    __tablename__ = "handoff"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"), index=True)
    target: Mapped[str] = mapped_column(String(20))  # espocrm | file
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued | sent | failed
    external_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class Suppression(Base):
    __tablename__ = "suppression"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(20))  # email | phone | domain | business
    value_hash: Mapped[str] = mapped_column(String(64), index=True)
    reason: Mapped[str] = mapped_column(String(100))
    source: Mapped[str] = mapped_column(String(100))
    added_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)

    __table_args__ = (
        UniqueConstraint("kind", "value_hash", name="uq_suppression_kind_value"),
    )


class GoldenLabel(Base):
    __tablename__ = "golden_label"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"))
    signal: Mapped[str] = mapped_column(String(100))
    truth: Mapped[str] = mapped_column(String(30))
    labelled_by: Mapped[str] = mapped_column(String(100))
    labelled_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)

    __table_args__ = (
        UniqueConstraint("business_id", "signal", name="uq_golden_biz_signal"),
    )


class ModelVersion(Base):
    __tablename__ = "model_version"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(20))  # default | challenger
    weights: Mapped[dict[str, Any]] = mapped_column(JSONB)
    trained_on_n: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class EventOutbox(Base):
    """Dev Spec §6 — retry-safe domain event stream."""

    __tablename__ = "event_outbox"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(50), index=True)
    business_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now, index=True)
    consumed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


# ---------------------------------------------------------------- §19 Problem + pressure
class Problem(Base):
    __tablename__ = "problem"

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    pack_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("pack.id"))
    name: Mapped[str] = mapped_column(String(200))
    areas: Mapped[list[str]] = mapped_column(ARRAY(String))
    kind: Mapped[str] = mapped_column(String(20))
    half_life_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB)

    __table_args__ = (CheckConstraint("kind IN ('structural','acute')"),)


class BusinessProblem(Base):
    __tablename__ = "business_problem"

    business_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("business.id"), primary_key=True
    )
    problem_id: Mapped[str] = mapped_column(String(100), ForeignKey("problem.id"), primary_key=True)
    strength: Mapped[float] = mapped_column(Numeric(4, 3))
    confidence: Mapped[str] = mapped_column(String(10))
    evidence_ids: Mapped[list[UUID]] = mapped_column(ARRAY(PGUUID(as_uuid=True)))
    first_seen: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    last_seen: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class TriggerEvent(Base):
    __tablename__ = "trigger_event"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"))
    type: Mapped[str] = mapped_column(String(100), index=True)
    observed_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    half_life_days: Mapped[int] = mapped_column(Integer)
    evidence_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("evidence_event.id"))


class PressureSnapshot(Base):
    __tablename__ = "pressure_snapshot"

    business_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("business.id"), primary_key=True
    )
    at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), primary_key=True, default=now)
    idx: Mapped[float] = mapped_column(Numeric(5, 2))
    direction: Mapped[str] = mapped_column(String(10))
    contributors: Mapped[dict[str, Any]] = mapped_column(JSONB)

    __table_args__ = (
        CheckConstraint("direction IN ('rising','steady','fading')"),
    )


# ---------------------------------------------------------------- §20 Panic alerts
class PanicWatch(Base):
    __tablename__ = "panic_watch"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    rule: Mapped[dict[str, Any]] = mapped_column(JSONB)
    style: Mapped[str] = mapped_column(String(20), default="instant")
    channel_order: Mapped[list[UUID]] = mapped_column(ARRAY(PGUUID(as_uuid=True)), default=list)
    quiet_start: Mapped[str | None] = mapped_column(String(5), nullable=True)  # "HH:MM"
    quiet_end: Mapped[str | None] = mapped_column(String(5), nullable=True)
    tz: Mapped[str] = mapped_column(String(50), default="Asia/Karachi")
    breakthrough_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cap_per_hour: Mapped[int] = mapped_column(Integer, default=5)
    cap_per_day: Mapped[int] = mapped_column(Integer, default=20)
    cooldown_days: Mapped[int] = mapped_column(Integer, default=7)
    expires_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    map_area_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("map_area.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)

    __table_args__ = (CheckConstraint("style IN ('instant','hourly','daily')"),)


class NotificationChannel(Base):
    __tablename__ = "notification_channel"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(20))  # inapp | ntfy | telegram | smtp | webhook | webpush
    label: Mapped[str] = mapped_column(String(100))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    healthy: Mapped[bool] = mapped_column(Boolean, default=True)
    last_ok_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class PanicAlert(Base):
    __tablename__ = "panic_alert"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    watch_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("panic_watch.id"))
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"))
    event: Mapped[str] = mapped_column(String(20))
    aspect: Mapped[str] = mapped_column(String(50))
    pressure: Mapped[int] = mapped_column(Integer)
    direction: Mapped[str] = mapped_column(String(10))
    evidence_ids: Mapped[list[UUID]] = mapped_column(ARRAY(PGUUID(as_uuid=True)))
    dedupe_key: Mapped[str] = mapped_column(String(300))
    unverified: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)

    __table_args__ = (
        UniqueConstraint("watch_id", "dedupe_key", name="uq_alert_watch_dedupe"),
        CheckConstraint("event IN ('new_match','escalation','new_trigger','reopen')"),
        CheckConstraint(
            "status IN ('pending','held','sent','digested','failed','read','dismissed')"
        ),
        Index("idx_panic_alert_watch_created", "watch_id", "created_at"),
    )


class AlertDelivery(Base):
    __tablename__ = "alert_delivery"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    alert_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("panic_alert.id"))
    channel_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("notification_channel.id"))
    attempted_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    ok: Mapped[bool] = mapped_column(Boolean)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class AlertFeedback(Base):
    __tablename__ = "alert_feedback"

    alert_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("panic_alert.id"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(30), primary_key=True)
    at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)

    __table_args__ = (
        CheckConstraint("kind IN ('not_a_fit','snooze','mute_watch','acted')"),
    )


# ---------------------------------------------------------------- §22 Map
class MapArea(Base):
    __tablename__ = "map_area"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    label: Mapped[str] = mapped_column(String(300))
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    radius_km: Mapped[float] = mapped_column(Numeric(5, 2), default=10)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)

    __table_args__ = (CheckConstraint("radius_km BETWEEN 1 AND 50"),)


# ---------------------------------------------------------------- §23 Skill-based
class SkillProfile(Base):
    __tablename__ = "skill_profile"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    owner_id: Mapped[str] = mapped_column(String(100))
    label: Mapped[str] = mapped_column(String(200))
    keywords: Mapped[list[str]] = mapped_column(ARRAY(String))
    look_for: Mapped[list[str]] = mapped_column(ARRAY(String))
    sources_enabled: Mapped[list[str]] = mapped_column(ARRAY(String))
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    archived_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class DemandSignal(Base):
    __tablename__ = "demand_signal"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("business.id"), index=True
    )
    skill_profile_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("skill_profile.id"), index=True
    )
    source: Mapped[str] = mapped_column(String(30))
    kind: Mapped[str] = mapped_column(String(30))  # missing | short_staffed | asking
    evidence_text: Mapped[str] = mapped_column(Text)
    evidence_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    detected_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True))


# ---------------------------------------------------------------- §24 Deep-tech
class ScoreHistory(Base):
    __tablename__ = "score_history"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("business.id"), index=True
    )
    score: Mapped[float] = mapped_column(Numeric(5, 2))
    gap_type: Mapped[str] = mapped_column(String(30))
    priority: Mapped[str] = mapped_column(String(10))
    recorded_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now, index=True)


class KgPerson(Base):
    __tablename__ = "kg_person"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    name_hint: Mapped[str] = mapped_column(String(300))
    linkedin_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class KgAffiliation(Base):
    __tablename__ = "kg_affiliation"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    person_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("kg_person.id"), index=True)
    business_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("business.id"), index=True
    )
    role_hint: Mapped[str | None] = mapped_column(String(200), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    source_signal_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("evidence_event.id")
    )


class LeadOutcome(Base):
    __tablename__ = "lead_outcome"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), ForeignKey("business.id"))
    outcome: Mapped[str] = mapped_column(String(30))
    recorded_by: Mapped[str] = mapped_column(String(100))
    recorded_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    score_at_outcome: Mapped[float | None] = mapped_column(Numeric(5, 2), nullable=True)


# ---------------------------------------------------------------- §21 SendingDomain + audit_log
class SendingDomain(Base):
    __tablename__ = "sending_domain"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    domain: Mapped[str] = mapped_column(String(300), unique=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    daily_cap: Mapped[int] = mapped_column(Integer, default=20)
    spf_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    dkim_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    dmarc_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    bounce_rate_7d: Mapped[float] = mapped_column(Float, default=0.0)
    complaint_rate_7d: Mapped[float] = mapped_column(Float, default=0.0)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    actor: Mapped[str] = mapped_column(String(100))
    table_name: Mapped[str] = mapped_column(String(100), index=True)
    row_id: Mapped[str] = mapped_column(String(100))
    action: Mapped[str] = mapped_column(String(20))
    at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now, index=True)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


# ---------------------------------------------------------------- Research tasks (Agentic + §19.7)
class ResearchTask(Base):
    __tablename__ = "research_task"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("business.id"), nullable=True
    )
    source_id: Mapped[str] = mapped_column(String(10), ForeignKey("source_registry.source_id"))
    task_type: Mapped[str] = mapped_column(String(50))
    reason: Mapped[str] = mapped_column(Text)
    instruction: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    assigned_to: Mapped[str | None] = mapped_column(String(100), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(50), nullable=True)
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


# ---------------------------------------------------------------- §27 bring-your-own
class ProspectListUpload(Base):
    __tablename__ = "prospect_list_upload"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    uploaded_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    uploaded_by: Mapped[str] = mapped_column(String(100), default="web_user")
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="processing")
    label: Mapped[str | None] = mapped_column(String(300), nullable=True)
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class ProspectListRow(Base):
    __tablename__ = "prospect_list_row"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    upload_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("prospect_list_upload.id")
    )
    email: Mapped[str | None] = mapped_column(String(300), nullable=True)
    website: Mapped[str | None] = mapped_column(String(500), nullable=True)
    processed_business_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("business.id"), nullable=True
    )
    name: Mapped[str | None] = mapped_column(String(300), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    city: Mapped[str | None] = mapped_column(String(200), nullable=True)
    state: Mapped[str | None] = mapped_column(String(100), nullable=True)
    trade: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending")


# ---------------------------------------------------------------- §28 AEO / §29 GEO / §30 Agency
class AiEngineMention(Base):
    __tablename__ = "ai_engine_mention"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("business.id"), index=True
    )
    engine: Mapped[str] = mapped_column(String(20))  # chatgpt | perplexity | gemini
    mentioned: Mapped[bool] = mapped_column(Boolean)
    checked_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)
    query_used: Mapped[str] = mapped_column(String(500))
    raw_answer_excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)


class GeoVisibilityModel(Base):
    __tablename__ = "geo_visibility"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_id)
    business_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("business.id"), index=True
    )
    overview_shown: Mapped[bool] = mapped_column(Boolean)
    mentioned: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    query_used: Mapped[str] = mapped_column(String(500))
    checked_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now)


class AgencyReadinessSignalsModel(Base):
    __tablename__ = "agency_readiness_signals"

    business_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("business.id"), primary_key=True
    )
    signals: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), default=now, onupdate=now)


# Convenient relationship stubs (optional) can be added later; keeping schema lean for v1.
__all__ = [
    "AgencyReadinessSignalsModel",
    "AiEngineMention",
    "AlertDelivery",
    "AlertFeedback",
    "Approval",
    "Audit",
    "AuditLog",
    "Base",
    "Business",
    "BusinessProblem",
    "Campaign",
    "Connector",
    "ConnectorHealth",
    "Contact",
    "ContactCheck",
    "CostLedger",
    "CrmSync",
    "DemandSignal",
    "DetectorRun",
    "EventOutbox",
    "EvidenceEventModel",
    "GateResultModel",
    "GeoVisibilityModel",
    "GoldenLabel",
    "IdentityLink",
    "KgAffiliation",
    "KgPerson",
    "LeadOutcome",
    "MapArea",
    "ModelVersion",
    "NotificationChannel",
    "Offer",
    "Outcome",
    "OutreachDraftModel",
    "Pack",
    "PanicAlert",
    "PanicWatch",
    "PressureSnapshot",
    "Problem",
    "ProspectListRow",
    "ProspectListUpload",
    "ResearchTask",
    "ScoreHistory",
    "ScoreSnapshot",
    "SendingDomain",
    "SkillProfile",
    "SourceRecord",
    "SourceRegistry",
    "Suppression",
    "TriggerEvent",
]
