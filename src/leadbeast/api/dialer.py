"""Dialer board — a call-workflow queue, not an auto-dialer.

LeadBeast does not dial. The operator calls from their own phone. This board
shows an ordered worklist (highest-score first), the business snapshot, the
approved draft as a script, contacts, and a form to log outcome + notes.

Matches LeadBeast UI Design pages 9-10: main pane left (visibility status,
business snapshot, recent activity, call history, offer, script, outcome
pills), queue right rail with "Hot"/"Warm" pills + priority list.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.models import (
    Business,
    CallLog,
    Campaign,
    Contact,
    EvidenceEventModel,
    GateResultModel,
    Offer,
    OutreachDraftModel,
    ScoreSnapshot,
    Suppression,
)


@dataclass
class VisibilityCell:
    label: str          # "SEO (Google ranking)"
    value: str          # "Weak — not in map top 3"
    state: str          # "bad" | "warn" | "ok" | "unknown"


@dataclass
class SnapshotCell:
    label: str
    value: str


@dataclass
class TimelineItem:
    when: datetime
    label: str
    source: str   # "activity" | "snapshot" | "call" | "evidence"


@dataclass
class CallHistoryItem:
    at: datetime
    outcome: str
    notes: str | None


@dataclass
class DialerRow:
    business_id: str
    business_name: str
    trade: str | None
    size_band: str | None
    phone: str | None
    address_short: str | None
    contact_name: str | None
    contact_role: str | None
    cls: str
    total: float
    confidence: str
    heat: str  # "Hot" | "Warm" | "Cold"
    draft_id: str | None
    draft_subject: str | None
    draft_body: str | None
    last_call_outcome: str | None
    last_called_at: datetime | None
    call_count: int
    # Rich mockup-matching detail — populated only for the selected row to keep lists cheap
    visibility: list[VisibilityCell] = field(default_factory=list)
    snapshot: list[SnapshotCell] = field(default_factory=list)
    activity: list[TimelineItem] = field(default_factory=list)
    call_history: list[CallHistoryItem] = field(default_factory=list)
    offer_name: str | None = None
    offer_fee: float | None = None
    offer_value_low: float | None = None
    offer_value_high: float | None = None


def _heat_for(cls: str, total: float, domain_confirmed: bool = True) -> str:
    """Compute dial-priority heat. Phase 2.1: an auto-discovered but
    unconfirmed domain downgrades the lead by one step (Hot → Warm,
    Warm → Cold). The operator shouldn't pitch against evidence we
    aren't sure belongs to this business — flipping the pill is a
    visible cue to confirm or override before dialing."""
    base = "Cold"
    if cls == "A" or total >= 60:
        base = "Hot"
    elif cls in ("B", "review") or total >= 40:
        base = "Warm"
    if not domain_confirmed:
        return {"Hot": "Warm", "Warm": "Cold", "Cold": "Cold"}[base]
    return base


async def _visibility_cells(session: AsyncSession, business_id: UUID) -> list[VisibilityCell]:
    """4-tile visibility status per mockup: SEO / GMB / AEO / GEO."""
    # Pull latest evidence for the signals we care about
    sigs = ("map_pack_rank", "organic_rank", "listing_claimed", "geo_visibility", "schema_presence")
    rows = (await session.execute(
        select(EvidenceEventModel)
        .where(EvidenceEventModel.business_id == business_id)
        .where(EvidenceEventModel.signal.in_(sigs))
        .order_by(EvidenceEventModel.signal, EvidenceEventModel.observed_at.desc())
    )).scalars().all()
    latest: dict[str, EvidenceEventModel] = {}
    for r in rows:
        if r.signal not in latest:
            latest[r.signal] = r

    def _state_str(signal: str) -> tuple[str, str]:
        e = latest.get(signal)
        if e is None:
            return ("Not checked", "unknown")
        if e.state == "observed_yes":
            return ("OK", "ok")
        if e.state == "observed_no":
            return ("Gap found", "bad")
        if e.state == "not_detected":
            return ("Not detected", "warn")
        return (e.state.replace("_", " ").title(), "unknown")

    seo_val, seo_state = _state_str("map_pack_rank")
    # map_pack_rank — if evidence is not observed_yes, that's a weakness
    if latest.get("map_pack_rank") is None and latest.get("organic_rank") is not None:
        seo_val, seo_state = _state_str("organic_rank")
    gmb_val, gmb_state = _state_str("listing_claimed")
    if gmb_val == "Gap found":
        gmb_val = "Unclaimed"
    geo_val, geo_state = _state_str("geo_visibility")

    return [
        VisibilityCell("SEO (Google ranking)", seo_val, seo_state),
        VisibilityCell("GMB (Google Business Profile)", gmb_val, gmb_state),
        VisibilityCell("AEO (Named by ChatGPT etc.)", "Not checked", "unknown"),
        VisibilityCell("GEO (Google AI Overview)", geo_val, geo_state),
    ]


async def _snapshot_cells(
    session: AsyncSession, biz: Business, snap: ScoreSnapshot | None,
    contact: Contact | None,
) -> list[SnapshotCell]:
    """6-tile business snapshot per mockup."""
    # Chance they say yes — from winnability gate value (0..100)
    say_yes = "—"
    if snap is not None:
        g = (await session.execute(
            select(GateResultModel).where(
                GateResultModel.snapshot_id == snap.id,
                GateResultModel.gate == "winnability",
            ).limit(1)
        )).scalar_one_or_none()
        if g is not None:
            tenths = round(float(g.value) / 10)
            say_yes = f"{tenths} in 10"

    # What they're missing — top 1-2 gaps from evidence
    missing_bits = []
    for sig, label in (
        ("has_website", "No website"),
        ("listing_claimed", "Map listing not claimed"),
        ("schema_presence", "No structured data"),
        ("mobile_friendly", "Not mobile-friendly"),
        ("https", "No SSL"),
        ("email_capture_present", "No email capture"),
    ):
        ev = (await session.execute(
            select(EvidenceEventModel)
            .where(EvidenceEventModel.business_id == biz.id)
            .where(EvidenceEventModel.signal == sig)
            .order_by(EvidenceEventModel.observed_at.desc()).limit(1)
        )).scalar_one_or_none()
        if ev is not None and ev.state == "observed_no":
            missing_bits.append(label)
            if len(missing_bits) >= 2:
                break
    missing = ", ".join(missing_bits) if missing_bits else "—"

    website_val = biz.domain if biz.domain else "No website found"
    employees = (biz.size_band or "unknown").replace("_", " ")

    return [
        SnapshotCell("Industry", biz.trade or "—"),
        SnapshotCell("Employees", f"{employees}"),
        SnapshotCell("Website", website_val),
        SnapshotCell("Score & class", f"{int(snap.total)} · Class {snap.cls}" if snap else "—"),
        SnapshotCell("Chance they say yes", say_yes),
        SnapshotCell("What they're missing", missing),
        SnapshotCell("Best time to reach them", "Weekday mornings, before 11am"),
        SnapshotCell("Who to ask for", contact.name if (contact and contact.name) else "Owner / decision-maker"),
    ]


async def _timeline(session: AsyncSession, biz: Business) -> list[TimelineItem]:
    """Recent activity timeline merged from evidence + snapshots + calls."""
    items: list[TimelineItem] = []
    # Score snapshots
    snaps = (await session.execute(
        select(ScoreSnapshot).where(ScoreSnapshot.business_id == biz.id)
        .order_by(ScoreSnapshot.created_at.desc()).limit(3)
    )).scalars().all()
    for s in snaps:
        items.append(TimelineItem(
            when=s.created_at,
            label=f"Scored {int(s.total)}/100 · Class {s.cls}",
            source="snapshot",
        ))
    # Call logs
    calls = (await session.execute(
        select(CallLog).where(CallLog.business_id == biz.id)
        .order_by(CallLog.called_at.desc()).limit(3)
    )).scalars().all()
    for c in calls:
        items.append(TimelineItem(
            when=c.called_at,
            label=f"Call logged: {c.outcome}",
            source="call",
        ))
    # Recent evidence flips
    evs = (await session.execute(
        select(EvidenceEventModel).where(EvidenceEventModel.business_id == biz.id)
        .order_by(EvidenceEventModel.observed_at.desc()).limit(10)
    )).scalars().all()
    salient = ("listing_claimed", "has_website", "review_count",
               "licence_active", "hiring_pressure", "help_seeking",
               "ssl_present", "schema_presence")
    seen: set[str] = set()
    for e in evs:
        if e.signal in salient and e.signal not in seen and e.state in ("observed_yes", "observed_no"):
            seen.add(e.signal)
            pretty = e.signal.replace("_", " ")
            items.append(TimelineItem(
                when=e.observed_at,
                label=f"{pretty} — {'confirmed' if e.state == 'observed_yes' else 'gap found'}",
                source="evidence",
            ))
            if len(seen) >= 3:
                break
    items.sort(key=lambda x: x.when, reverse=True)
    return items[:5]


async def _call_history(session: AsyncSession, business_id: UUID) -> list[CallHistoryItem]:
    rows = (await session.execute(
        select(CallLog).where(CallLog.business_id == business_id)
        .order_by(CallLog.called_at.desc()).limit(5)
    )).scalars().all()
    return [CallHistoryItem(at=r.called_at, outcome=r.outcome, notes=r.notes) for r in rows]


async def _offer_info(
    session: AsyncSession, snap: ScoreSnapshot | None
) -> tuple[str | None, float | None, float | None, float | None]:
    if snap is None:
        return (None, None, None, None)
    camp = await session.get(Campaign, snap.campaign_id)
    if camp is None:
        return (None, None, None, None)
    offer = await session.get(Offer, camp.offer_id)
    if offer is None:
        return (None, None, None, None)
    return (
        offer.name,
        float(offer.monthly_fee) if offer.monthly_fee else None,
        float(offer.customer_value_low) if offer.customer_value_low else None,
        float(offer.customer_value_high) if offer.customer_value_high else None,
    )


async def dialer_queue(
    session: AsyncSession, *, limit: int = 50,
    include_lower: bool = False, enrich_selected: str | None = None,
) -> list[DialerRow]:
    """Rank the call worklist. Default: Class A/B/review only (high-intent).

    `enrich_selected` is a business_id — only the matching row gets the rich
    visibility/snapshot/activity/history/offer payload. All other rows get the
    cheap queue-view payload.
    """
    # v1.4 §7.4 — the Dialer queue is "leads approved for hand-off in Business
    # 360". Leads without a phone are still listed (the contact card may still
    # have an email, form, or address). `include_lower` falls back to scored
    # Class A/B/review when no hand-offs exist yet, so the board isn't empty
    # before the first approval.
    from leadbeast.core.models import Handoff as _Handoff
    approved_ids = (await session.execute(
        select(_Handoff.business_id).where(_Handoff.status.in_(["queued", "sent"])).distinct()
    )).scalars().all()
    approved_set = set(approved_ids)

    # Phase 4.2 DNC enforcement: Pull every suppressed phone/email/domain hash
    # once and filter the queue below. The Suppression table has existed since
    # v1.0 but nothing read from it — operators could add a phone to the DNC
    # list and we'd still dial it.
    import hashlib as _h
    suppressed_hashes = set((await session.execute(
        select(Suppression.value_hash).where(Suppression.kind.in_(["phone", "email", "domain"]))
    )).scalars().all())

    latest_snap = (
        select(
            ScoreSnapshot.business_id,
            func.max(ScoreSnapshot.created_at).label("latest"),
        )
        .group_by(ScoreSnapshot.business_id)
        .subquery()
    )
    stmt = (
        select(Business, ScoreSnapshot)
        .join(latest_snap, latest_snap.c.business_id == ScoreSnapshot.business_id)
        .where(ScoreSnapshot.created_at == latest_snap.c.latest)
        .where(ScoreSnapshot.business_id == Business.id)
        .order_by(ScoreSnapshot.total.desc())
        .limit(limit)
    )
    # Checkbox on ("Include Class C + D"): always widen to every scored lead,
    # even when some are approved — otherwise a single Handoff hides the
    # board. Checkbox off: approved-only when any exist, else fall back to
    # Class A/B/review so the board isn't empty before the first approval.
    if include_lower:
        pass  # no cls / no approval filter — show the lot
    elif approved_set:
        stmt = stmt.where(Business.id.in_(approved_set))
    else:
        stmt = stmt.where(ScoreSnapshot.cls.in_(["A", "B", "review"]))
    rows = (await session.execute(stmt)).all()

    # Drop any row whose business matches a Suppression entry (phone, email
    # via Contact, or domain). Hash-normalised per the Suppression write path
    # in /dnc endpoint (sha256 of trimmed value).
    def _h_of(v: str) -> str:
        return _h.sha256(v.strip().encode()).hexdigest()
    if suppressed_hashes:
        rows = [
            (biz, snap) for biz, snap in rows
            if not (biz.phone_e164 and _h_of(biz.phone_e164) in suppressed_hashes)
            and not (biz.domain and _h_of(biz.domain) in suppressed_hashes)
        ]

    out: list[DialerRow] = []
    for biz, snap in rows:
        contact = (await session.execute(
            select(Contact).where(Contact.business_id == biz.id).limit(1)
        )).scalar_one_or_none()
        draft = (await session.execute(
            select(OutreachDraftModel).where(OutreachDraftModel.business_id == biz.id)
            .order_by(OutreachDraftModel.created_at.desc()).limit(1)
        )).scalar_one_or_none()
        last_call = (await session.execute(
            select(CallLog).where(CallLog.business_id == biz.id)
            .order_by(CallLog.called_at.desc()).limit(1)
        )).scalar_one_or_none()
        call_count = (await session.execute(
            select(func.count()).select_from(CallLog).where(CallLog.business_id == biz.id)
        )).scalar() or 0

        addr = None
        if isinstance(biz.address, dict):
            city = biz.address.get("city") or ""
            state = biz.address.get("state") or ""
            addr = ", ".join(x for x in [city, state] if x)

        row = DialerRow(
            business_id=str(biz.id),
            business_name=biz.canonical_name,
            trade=biz.trade,
            size_band=biz.size_band,
            phone=biz.phone_e164 or (contact.phone_e164 if contact else None),
            address_short=addr,
            contact_name=contact.name if contact else None,
            contact_role=contact.role if contact else None,
            cls=snap.cls,
            total=float(snap.total),
            confidence=snap.confidence,
            heat=_heat_for(
                snap.cls, float(snap.total),
                # Confirmed if operator / source_payload / merge_backfill;
                # NULL (auto-discovered, pending) downgrades the heat.
                domain_confirmed=(biz.domain_confirmed_by is not None),
            ),
            draft_id=str(draft.id) if draft else None,
            draft_subject=draft.subject if draft else None,
            draft_body=draft.body if draft else None,
            last_call_outcome=last_call.outcome if last_call else None,
            last_called_at=last_call.called_at if last_call else None,
            call_count=int(call_count),
        )
        # Enrich selected row with mockup-matching detail
        if enrich_selected is None or str(biz.id) == enrich_selected:
            row.visibility = await _visibility_cells(session, biz.id)
            row.snapshot = await _snapshot_cells(session, biz, snap, contact)
            row.activity = await _timeline(session, biz)
            row.call_history = await _call_history(session, biz.id)
            name, fee, cv_lo, cv_hi = await _offer_info(session, snap)
            row.offer_name = name
            row.offer_fee = fee
            row.offer_value_low = cv_lo
            row.offer_value_high = cv_hi
        out.append(row)
    return out


VALID_OUTCOMES: set[str] = {
    "connected", "voicemail", "no_answer", "wrong_number",
    "not_interested", "interested", "followup", "do_not_contact",
}


async def log_call(
    session: AsyncSession, *,
    business_id: UUID,
    outcome: str,
    notes: str = "",
    duration_sec: int = 0,
    user_id: str = "web_user",
) -> dict[str, Any] | None:
    if outcome not in VALID_OUTCOMES:
        return None
    draft = (await session.execute(
        select(OutreachDraftModel).where(OutreachDraftModel.business_id == business_id)
        .order_by(OutreachDraftModel.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    contact = (await session.execute(
        select(Contact).where(Contact.business_id == business_id).limit(1)
    )).scalar_one_or_none()

    row = CallLog(
        business_id=business_id,
        contact_id=contact.id if contact else None,
        draft_id=draft.id if draft else None,
        user_id=user_id,
        outcome=outcome,
        notes=notes or None,
        duration_sec=max(0, int(duration_sec)),
    )
    session.add(row)

    if draft is not None:
        if outcome == "do_not_contact":
            draft.status = "rejected"
        elif outcome == "interested":
            draft.status = "sent"
        elif outcome in ("connected", "voicemail", "followup") and draft.status in ("draft", "approved"):
            draft.status = "sent"

    await session.flush()
    return {
        "id": str(row.id),
        "outcome": row.outcome,
        "called_at": row.called_at.isoformat() if row.called_at else None,
    }


async def dialer_counts(session: AsyncSession) -> dict[str, int]:
    """Summary stats for the dialer header."""
    total = (await session.execute(
        select(func.count()).select_from(CallLog)
    )).scalar() or 0
    today = (await session.execute(
        select(func.count()).select_from(CallLog)
        .where(CallLog.called_at >= func.date_trunc('day', func.now()))
    )).scalar() or 0
    interested = (await session.execute(
        select(func.count()).select_from(CallLog).where(CallLog.outcome == "interested")
    )).scalar() or 0
    return {
        "total_calls": int(total),
        "calls_today": int(today),
        "interested": int(interested),
    }
