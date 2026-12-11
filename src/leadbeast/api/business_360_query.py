"""Rich Business 360 payload — matches the UI Design canvas panels.

Panels per spec: Evidence table + Other agency opportunities tile grid +
3-peer comparison + Problems found + Operating style + Marketing tools
detected + Is-it-worth-the-price payback + Checks-before-outreach + the
recommended move with editable draft opener.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.models import (
    Audit,
    Business,
    Contact,
    EvidenceEventModel,
    GateResultModel,
    OutreachDraftModel,
    ScoreSnapshot,
    Suppression,
)


_AGENCY_SIGNALS: list[tuple[str, str, str]] = [
    # (signal name in evidence_event, display label, what it maps to as an offer)
    ("social_presence", "Social media presence", "Social media management"),
    ("fb_present", "Facebook page", "Facebook ads / posting"),
    ("ig_present", "Instagram presence", "Instagram content"),
    ("li_present", "LinkedIn presence", "LinkedIn B2B outreach"),
    ("ads_seen", "Paid ads activity", "Paid ads management"),
    ("email_capture_present", "Email capture / newsletter", "Email marketing"),
    ("blog_activity_gap", "Blog / content activity", "Content marketing"),
    ("review_response_rate", "Reviews response rate", "Reputation management"),
    ("branding_consistency", "Branding consistency", "Branding / design"),
    ("analytics_tracking_present", "Analytics tracking", "Analytics setup"),
    ("chatbot_present", "Chatbot on site", "Chatbot widget"),
    ("nap_consistency", "Listing consistency (NAP)", "Listing cleanup"),
    ("platform_age", "Website platform", "Website rebuild"),
    ("ssl_present", "SSL / HTTPS", "Security fix"),
    ("agency_mobile_friendly", "Mobile-friendly site", "Mobile optimization"),
    ("ecommerce_ready", "E-commerce readiness", "Online store"),
    ("has_website", "Has website", "Website build"),
    ("listing_claimed", "Map listing claimed", "GBP claim / optimization"),
]


@dataclass
class AgencyTile:
    signal: str
    label: str
    offer_name: str
    state: str
    value_summary: str | None


@dataclass
class PeerRow:
    name: str
    trade: str | None
    distance_km: float
    map_rank: int | None
    reviews: int | None
    has_website: bool | None


@dataclass
class ProblemRow:
    problem_id: str
    name: str
    area: str
    strength: str
    evidence_summary: str


@dataclass
class CheckRow:
    label: str
    status: str  # "Pass" | "Due" | "Clear" | "Fail"
    detail: str | None


async def _latest_evidence(
    session: AsyncSession, *, business_id: UUID
) -> dict[str, EvidenceEventModel]:
    """Latest evidence_event per signal."""
    rows = (await session.execute(
        select(EvidenceEventModel)
        .where(EvidenceEventModel.business_id == business_id)
        .order_by(EvidenceEventModel.signal, EvidenceEventModel.observed_at.desc())
    )).scalars().all()
    out: dict[str, EvidenceEventModel] = {}
    for r in rows:
        if r.signal not in out:
            out[r.signal] = r
    return out


def _state_summary(ev: EvidenceEventModel | None) -> str:
    if ev is None:
        return "not checked"
    pretty = {
        "observed_yes": "found",
        "observed_no": "not found",
        "not_detected": "not detected",
        "unknown": "unknown",
        "conflicting": "conflicting",
        "inferred": "inferred",
        "manually_verified": "verified",
        "stale": "stale",
    }
    return pretty.get(ev.state, ev.state)


async def agency_tiles(session: AsyncSession, *, business_id: UUID) -> list[AgencyTile]:
    evs = await _latest_evidence(session, business_id=business_id)
    tiles: list[AgencyTile] = []
    for signal, label, offer_name in _AGENCY_SIGNALS:
        ev = evs.get(signal)
        tiles.append(
            AgencyTile(
                signal=signal, label=label, offer_name=offer_name,
                state=ev.state if ev else "not_checked",
                value_summary=_state_summary(ev),
            )
        )
    return tiles


async def nearby_peers(
    session: AsyncSession, *, business_id: UUID, limit: int = 3
) -> list[PeerRow]:
    """Find up to 3 nearest businesses in the same trade within 20km."""
    biz = await session.get(Business, business_id)
    if biz is None or biz.lat is None or biz.lng is None:
        return []
    from sqlalchemy import bindparam, text
    stmt = text(
        """
        SELECT b.id, b.canonical_name, b.trade,
               ST_Distance(b.geom, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography) AS d_m
        FROM business b
        WHERE b.id != :bid
          AND b.geom IS NOT NULL
          AND b.trade = :trade
          AND ST_DWithin(b.geom, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography, 20000)
        ORDER BY d_m ASC
        LIMIT :lim
        """
    ).bindparams(
        bindparam("lat", float(biz.lat)),
        bindparam("lng", float(biz.lng)),
        bindparam("bid", business_id),
        bindparam("trade", biz.trade or ""),
        bindparam("lim", limit),
    )
    rows = (await session.execute(stmt)).mappings().all()
    peers: list[PeerRow] = []
    for r in rows:
        peer_evs = await _latest_evidence(session, business_id=r["id"])
        peers.append(
            PeerRow(
                name=r["canonical_name"],
                trade=r["trade"],
                distance_km=round(float(r["d_m"]) / 1000.0, 2),
                map_rank=None,
                reviews=None,
                has_website=peer_evs.get("has_website").state == "observed_yes" if peer_evs.get("has_website") else None,
            )
        )
    return peers


async def problems_found(session: AsyncSession, *, business_id: UUID) -> list[ProblemRow]:
    """Synthesize visible gaps as 'problems' from the current evidence state."""
    evs = await _latest_evidence(session, business_id=business_id)
    problems: list[ProblemRow] = []

    def _add(pid: str, name: str, area: str, strength: str, signal: str) -> None:
        ev = evs.get(signal)
        detail = _state_summary(ev)
        problems.append(ProblemRow(
            problem_id=pid, name=name, area=area,
            strength=strength, evidence_summary=f"{signal} = {detail}",
        ))

    if (ev := evs.get("has_website")) and ev.state == "observed_no":
        _add("no_website", "No website found", "Visibility", "Strong", "has_website")
    if (ev := evs.get("listing_claimed")) and ev.state == "observed_no":
        _add("unclaimed_listing", "Map listing not claimed", "Visibility", "Strong", "listing_claimed")
    if (ev := evs.get("ssl_present")) and ev.state == "observed_no":
        _add("no_ssl", "Site not using HTTPS", "Technology", "Medium", "ssl_present")
    if (ev := evs.get("schema_presence")) and ev.state in ("observed_no", "not_detected"):
        _add("no_schema", "No structured data on site", "SEO", "Medium", "schema_presence")
    if (ev := evs.get("social_presence")) and ev.state == "observed_no":
        _add("no_social", "No social profiles linked", "Marketing", "Medium", "social_presence")
    if (ev := evs.get("email_capture_present")) and ev.state == "observed_no":
        _add("no_email_capture", "No email capture", "Marketing", "Medium", "email_capture_present")
    if (ev := evs.get("analytics_tracking_present")) and ev.state == "observed_no":
        _add("no_analytics", "No analytics installed", "Measurement", "Medium", "analytics_tracking_present")

    return problems


async def payback_range(
    session: AsyncSession, *, business_id: UUID
) -> tuple[float, float] | None:
    audit = (await session.execute(
        select(Audit).where(Audit.business_id == business_id)
        .order_by(Audit.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    if audit is None or not audit.payback:
        return None
    return (
        float(audit.payback.get("low", 0.0)),
        float(audit.payback.get("high", 0.0)),
    )


async def checks_before_outreach(
    session: AsyncSession, *, business_id: UUID
) -> list[CheckRow]:
    """Dev Spec §9 checks that must pass before outreach."""
    biz = await session.get(Business, business_id)
    if biz is None:
        return []

    checks: list[CheckRow] = []

    snap = (await session.execute(
        select(ScoreSnapshot).where(ScoreSnapshot.business_id == business_id)
        .order_by(ScoreSnapshot.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    gates = []
    if snap:
        gates = (await session.execute(
            select(GateResultModel).where(GateResultModel.snapshot_id == snap.id)
        )).scalars().all()

    def _gate(label: str, name: str) -> None:
        g = next((x for x in gates if x.gate == name), None)
        if g is None:
            checks.append(CheckRow(label=label, status="Due", detail="not scored yet"))
            return
        checks.append(CheckRow(
            label=label,
            status="Pass" if g.passed else "Fail",
            detail=g.reason or (f"{g.value}/{g.threshold}" if g.threshold is not None else None),
        ))

    _gate("Active & busy check", "vitality")
    _gate("Right fit for us", "service_fit")
    _gate("Likely to say yes", "winnability")
    _gate("Contact info works", "deliverability")

    # Suppression
    sup = (await session.execute(
        select(func.count()).select_from(Suppression)
        .where(Suppression.kind == "business")
    )).scalar() or 0
    checks.append(CheckRow(
        label="Do-not-contact list",
        status="Clear" if sup == 0 else "Fail",
        detail=None if sup == 0 else f"{sup} suppressions in effect",
    ))

    # Contact present
    contact_count = (await session.execute(
        select(func.count()).select_from(Contact)
        .where(Contact.business_id == business_id)
    )).scalar() or 0
    checks.append(CheckRow(
        label="Contact present",
        status="Pass" if contact_count > 0 else "Due",
        detail=f"{contact_count} contact(s) on file" if contact_count else "need to find",
    ))

    return checks


async def latest_draft(
    session: AsyncSession, *, business_id: UUID
) -> OutreachDraftModel | None:
    return (await session.execute(
        select(OutreachDraftModel).where(OutreachDraftModel.business_id == business_id)
        .order_by(OutreachDraftModel.created_at.desc()).limit(1)
    )).scalar_one_or_none()


async def rich_business_360(
    session: AsyncSession, *, business_id: UUID
) -> dict[str, Any]:
    biz = await session.get(Business, business_id)
    if biz is None:
        return {}

    snap = (await session.execute(
        select(ScoreSnapshot).where(ScoreSnapshot.business_id == business_id)
        .order_by(ScoreSnapshot.created_at.desc()).limit(1)
    )).scalar_one_or_none()

    # Latest evidence sorted by observed time
    evs = (await session.execute(
        select(EvidenceEventModel)
        .where(EvidenceEventModel.business_id == business_id)
        .order_by(EvidenceEventModel.observed_at.desc())
    )).scalars().all()
    now = (await session.execute(func.statement_timestamp().select())).scalar()
    evidence_rows = [{
        "signal": e.signal, "state": e.state, "source": e.source,
        "source_url": e.source_url,
        "age_days": (now - e.observed_at).days if now else 0,
        "confidence": e.confidence,
    } for e in evs]

    gates = []
    if snap:
        gates = (await session.execute(
            select(GateResultModel).where(GateResultModel.snapshot_id == snap.id)
        )).scalars().all()

    agency = await agency_tiles(session, business_id=business_id)
    peers = await nearby_peers(session, business_id=business_id)
    problems = await problems_found(session, business_id=business_id)
    payback = await payback_range(session, business_id=business_id)
    checks = await checks_before_outreach(session, business_id=business_id)
    draft = await latest_draft(session, business_id=business_id)
    contacts = (await session.execute(
        select(Contact).where(Contact.business_id == business_id).limit(10)
    )).scalars().all()

    # Operating style + marketing stack summaries from evidence
    ev_by_sig = {e.signal: e for e in evs}
    operating_style = None
    if (op := ev_by_sig.get("operating_style")) and isinstance(op.value, dict):
        operating_style = op.value.get("style")
    marketing_tools: list[str] = []
    for sig in ("cms", "pixels", "chat_widget", "booking_widget", "email_platform"):
        ev = ev_by_sig.get(sig)
        if ev and ev.state == "observed_yes" and isinstance(ev.value, dict):
            tool = ev.value.get("cms") or ev.value.get("tools")
            if tool:
                marketing_tools.append(f"{sig}: {tool}")

    # CRM sync status (shown as a pill in the right rail)
    from leadbeast.core.models import CrmSync as _CrmSync
    crm_syncs = (await session.execute(
        select(_CrmSync).where(_CrmSync.business_id == business_id)
        .order_by(_CrmSync.last_synced_at.desc()).limit(3)
    )).scalars().all()

    # Skill profile matches — which operator profiles this business fits
    from leadbeast.api.skill_matcher import matches_for_business
    skill_matches = await matches_for_business(session, business_id=business_id)

    return {
        "business": biz,
        "snapshot": snap,
        "gates": gates,
        "evidence": evidence_rows,
        "agency_tiles": agency,
        "peers": peers,
        "problems": problems,
        "payback": payback,
        "checks": checks,
        "draft": draft,
        "contacts": contacts,
        "operating_style": operating_style,
        "marketing_tools": marketing_tools,
        "crm_syncs": [{
            "crm": c.crm, "crm_id": c.crm_id, "synced_at": c.last_synced_at
        } for c in crm_syncs],
        "skill_matches": [{
            "profile_id": m.profile_id, "label": m.profile_label,
            "matched": m.matched_signals, "total": m.total_signals,
            "ratio": m.ratio,
        } for m in skill_matches],
    }
