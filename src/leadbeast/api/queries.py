"""Service functions behind the UI screens (Dev Spec §14).

OpportunityQuery, BusinessView, CampaignService, MarketService, etc. — thin
wrappers over SQL that the Jinja templates call via the FastAPI routes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.models import (
    Audit,
    Business,
    CustomerRecord,
    EvidenceEventModel,
    GateResultModel,
    Handoff,
    OpportunityHide,
    ScoreSnapshot,
    SourceRecord,
)


@dataclass
class PendingRow:
    """Discovered but not-yet-scored lead — surfaced on Opportunities so the
    operator sees Overture's output immediately instead of waiting for the
    ~141s-per-business scoring queue to drain first.
    """
    business_id: UUID
    name: str
    trade: str | None
    phone: str | None
    size_band: str
    source: str  # 'overture' | 'overpass' | …


@dataclass
class OpportunityRow:
    business_id: UUID
    name: str
    trade: str | None
    size_band: str
    cls: str
    total: float
    gap_summary: str
    status: str
    phone: str | None = None
    # Phase 2.1 precision gate: when True, the template shows an ⏳
    # icon next to the business name so the operator knows to review
    # the auto-discovered domain before relying on it.
    domain_pending: bool = False


async def opportunity_rows(
    session: AsyncSession, *,
    limit: int = 50,
    offset: int = 0,
    campaign_id: UUID | None = None,
    cls_filter: str | None = None,
    gap_filter: str | None = None,
    sort: str = "score_desc",
    include_hidden: bool = False,
    only_hidden: bool = False,
) -> list[OpportunityRow]:
    """Latest score_snapshot per business, sorted + paginated.

    sort: score_desc | score_asc | name_asc | name_desc | cls_asc | cls_desc
    include_hidden = True → show hidden alongside active
    only_hidden     = True → show ONLY currently-hidden rows (for the Hidden tab)
    """
    subq = (
        select(
            ScoreSnapshot.business_id,
            func.max(ScoreSnapshot.created_at).label("latest_at"),
        )
        .group_by(ScoreSnapshot.business_id)
        .subquery()
    )
    sort_map = {
        "score_desc": ScoreSnapshot.total.desc(),
        "score_asc": ScoreSnapshot.total.asc(),
        "name_asc": Business.canonical_name.asc(),
        "name_desc": Business.canonical_name.desc(),
        "cls_asc": ScoreSnapshot.cls.asc(),
        "cls_desc": ScoreSnapshot.cls.desc(),
    }
    stmt = (
        select(ScoreSnapshot, Business)
        .join(subq, (ScoreSnapshot.business_id == subq.c.business_id)
                   & (ScoreSnapshot.created_at == subq.c.latest_at))
        .join(Business, Business.id == ScoreSnapshot.business_id)
        .order_by(sort_map.get(sort, ScoreSnapshot.total.desc()))
        .offset(max(0, offset))
        .limit(min(200, max(1, limit)))
    )
    if campaign_id is not None:
        stmt = stmt.where(ScoreSnapshot.campaign_id == campaign_id)
    if cls_filter:
        stmt = stmt.where(ScoreSnapshot.cls == cls_filter)

    # Hidden filter: by default, exclude businesses with an active hide row.
    hidden_business_ids: set[UUID] = set()
    if not include_hidden or only_hidden:
        _hides = (await session.execute(
            select(OpportunityHide.business_id)
            .where(OpportunityHide.restored_at.is_(None))
        )).scalars().all()
        hidden_business_ids = set(_hides)
    if only_hidden:
        if hidden_business_ids:
            stmt = stmt.where(Business.id.in_(hidden_business_ids))
        else:
            return []  # nothing hidden
    elif not include_hidden and hidden_business_ids:
        stmt = stmt.where(Business.id.notin_(hidden_business_ids))

    rows: list[OpportunityRow] = []
    for snap, biz in (await session.execute(stmt)).all():
        gap_summary = ", ".join(snap.gap_types or []) or "—"
        if gap_filter and gap_filter.lower() not in gap_summary.lower():
            continue
        rows.append(
            OpportunityRow(
                business_id=biz.id,
                name=biz.canonical_name,
                trade=biz.trade,
                size_band=biz.size_band,
                cls=snap.cls,
                total=float(snap.total),
                gap_summary=gap_summary,
                status=biz.status,
                phone=biz.phone_e164,
                domain_pending=(biz.domain is not None and biz.domain_confirmed_by is None),
            )
        )
    return rows


async def opportunity_count(
    session: AsyncSession, *,
    campaign_id: UUID | None = None,
    cls_filter: str | None = None,
    include_hidden: bool = False,
    only_hidden: bool = False,
) -> int:
    """Total matching rows — same filters as opportunity_rows, no limit/offset."""
    subq = (
        select(
            ScoreSnapshot.business_id,
            func.max(ScoreSnapshot.created_at).label("latest_at"),
        )
        .group_by(ScoreSnapshot.business_id)
        .subquery()
    )
    stmt = (
        select(func.count())
        .select_from(ScoreSnapshot)
        .join(subq, (ScoreSnapshot.business_id == subq.c.business_id)
                   & (ScoreSnapshot.created_at == subq.c.latest_at))
        .join(Business, Business.id == ScoreSnapshot.business_id)
    )
    if campaign_id is not None:
        stmt = stmt.where(ScoreSnapshot.campaign_id == campaign_id)
    if cls_filter:
        stmt = stmt.where(ScoreSnapshot.cls == cls_filter)
    if not include_hidden or only_hidden:
        _hides = (await session.execute(
            select(OpportunityHide.business_id)
            .where(OpportunityHide.restored_at.is_(None))
        )).scalars().all()
        if only_hidden:
            if not _hides:
                return 0
            stmt = stmt.where(Business.id.in_(set(_hides)))
        elif _hides:
            stmt = stmt.where(Business.id.notin_(set(_hides)))
    return int((await session.execute(stmt)).scalar() or 0)


async def pending_discovered_rows(
    session: AsyncSession, *,
    campaign_id: UUID | None = None,
    limit: int = 50,
) -> list[PendingRow]:
    """Businesses discovered but not yet scored.

    Primary path: join via SourceRecord.campaign_id (set by every post-M3
    discovery call, same lineage /process-all uses). Fallback when a
    campaign is selected but has zero SourceRecord lineage (older rows,
    manual imports, or campaigns created before the campaign_id column
    existed): show every globally-unscored business so the operator still
    sees the queue instead of staring at a blank page.
    """
    async def _pending(scope_to_campaign: bool) -> list[PendingRow]:
        sub_scored = (
            select(ScoreSnapshot.business_id)
            .where(ScoreSnapshot.campaign_id == campaign_id) if campaign_id is not None
            else select(ScoreSnapshot.business_id)
        ).subquery()
        if scope_to_campaign:
            stmt = (
                select(Business, SourceRecord.source)
                .join(SourceRecord, SourceRecord.business_id == Business.id)
                .where(SourceRecord.campaign_id == campaign_id)
                .where(Business.id.notin_(select(sub_scored.c.business_id)))
                .order_by(Business.canonical_name.asc())
                .limit(min(200, max(1, limit)))
            )
        else:
            stmt = (
                select(Business, Business.trade.label("source"))  # source placeholder
                .outerjoin(ScoreSnapshot, ScoreSnapshot.business_id == Business.id)
                .where(ScoreSnapshot.id.is_(None))
                .order_by(Business.canonical_name.asc())
                .limit(min(200, max(1, limit)))
            )
        seen: set[UUID] = set()
        out: list[PendingRow] = []
        for biz, source in (await session.execute(stmt)).all():
            if biz.id in seen:
                continue
            seen.add(biz.id)
            out.append(PendingRow(
                business_id=biz.id,
                name=biz.canonical_name,
                trade=biz.trade,
                phone=biz.phone_e164,
                size_band=biz.size_band or "—",
                source=(source if scope_to_campaign else "—") or "—",
            ))
        return out

    if campaign_id is not None:
        rows = await _pending(scope_to_campaign=True)
        if rows:
            return rows
        # No per-campaign lineage — show the global queue so the operator at
        # least sees something they can process.
        return await _pending(scope_to_campaign=False)
    return await _pending(scope_to_campaign=False)


async def opportunity_stats(
    session: AsyncSession, *,
    campaign_id: UUID | None = None,
) -> dict[str, int]:
    """Headline numbers — optionally scoped to one campaign.

    v1.4 §7.1: Found, Passed active-&-busy, Class A+B, Ready for OK, New customers.
    Keeps older keys (businesses, scored, class_a_b) for template back-compat.
    """
    if campaign_id is None:
        total_biz = (await session.execute(select(func.count()).select_from(Business))).scalar() or 0
        scored = (await session.execute(
            select(func.count(func.distinct(ScoreSnapshot.business_id)))
        )).scalar() or 0
        cls_subq = (
            select(
                ScoreSnapshot.business_id,
                func.max(ScoreSnapshot.created_at).label("latest_at"),
            ).group_by(ScoreSnapshot.business_id).subquery()
        )
        top = (await session.execute(
            select(ScoreSnapshot.cls)
            .join(cls_subq, (ScoreSnapshot.business_id == cls_subq.c.business_id)
                           & (ScoreSnapshot.created_at == cls_subq.c.latest_at))
        )).scalars().all()
    else:
        total_biz = (await session.execute(
            select(func.count(func.distinct(ScoreSnapshot.business_id)))
            .where(ScoreSnapshot.campaign_id == campaign_id)
        )).scalar() or 0
        scored = total_biz
        top = (await session.execute(
            select(ScoreSnapshot.cls).where(ScoreSnapshot.campaign_id == campaign_id)
        )).scalars().all()

    # v1.4 §7.1 extra counts — when a campaign is active, scope these to the
    # businesses scored in that campaign. Otherwise they contradict `found`
    # (eg. Found=0 / Passed=240 because other campaigns have leads).
    passed_vitality_stmt = (
        select(func.count(func.distinct(GateResultModel.snapshot_id)))
        .where(GateResultModel.gate == "vitality")
        .where(GateResultModel.passed.is_(True))
    )
    if campaign_id is not None:
        passed_vitality_stmt = (
            passed_vitality_stmt
            .join(ScoreSnapshot, ScoreSnapshot.id == GateResultModel.snapshot_id)
            .where(ScoreSnapshot.campaign_id == campaign_id)
        )
    passed_vitality = (await session.execute(passed_vitality_stmt)).scalar() or 0

    if campaign_id is not None:
        campaign_business_ids = (await session.execute(
            select(func.distinct(ScoreSnapshot.business_id))
            .where(ScoreSnapshot.campaign_id == campaign_id)
        )).scalars().all()
    else:
        campaign_business_ids = None

    ready_for_ok_stmt = (
        select(func.count()).select_from(Handoff)
        .where(Handoff.status == "queued")
    )
    if campaign_business_ids is not None:
        if not campaign_business_ids:
            ready_for_ok = 0
            ready_for_ok_stmt = None
        else:
            ready_for_ok_stmt = ready_for_ok_stmt.where(
                Handoff.business_id.in_(campaign_business_ids)
            )
    if ready_for_ok_stmt is not None:
        ready_for_ok = (await session.execute(ready_for_ok_stmt)).scalar() or 0

    new_customers_stmt = (
        select(func.count()).select_from(CustomerRecord)
        .where(CustomerRecord.status == "new_customer")
    )
    if campaign_business_ids is not None:
        if not campaign_business_ids:
            new_customers = 0
            new_customers_stmt = None
        else:
            new_customers_stmt = new_customers_stmt.where(
                CustomerRecord.business_id.in_(campaign_business_ids)
            )
    if new_customers_stmt is not None:
        new_customers = (await session.execute(new_customers_stmt)).scalar() or 0

    hidden_stmt = (
        select(func.count()).select_from(OpportunityHide)
        .where(OpportunityHide.restored_at.is_(None))
    )
    if campaign_business_ids is not None:
        if not campaign_business_ids:
            hidden_count = 0
            hidden_stmt = None
        else:
            hidden_stmt = hidden_stmt.where(
                OpportunityHide.business_id.in_(campaign_business_ids)
            )
    if hidden_stmt is not None:
        hidden_count = (await session.execute(hidden_stmt)).scalar() or 0

    classA = sum(1 for c in top if c == "A")
    classB = sum(1 for c in top if c == "B")
    return {
        # v1.4 §7.1 primary labels
        "found": total_biz,
        "passed_vitality": int(passed_vitality),
        "class_a_b": classA + classB,
        "ready_for_ok": int(ready_for_ok),
        "new_customers": int(new_customers),
        "hidden_count": int(hidden_count),
        # Back-compat keys for the old template code paths
        "businesses": total_biz,
        "scored": scored,
    }


@dataclass
class EvidenceRow:
    signal: str
    state: str
    source: str
    source_url: str | None
    age_days: int
    confidence: str


async def business_360(session: AsyncSession, *, business_id: UUID) -> dict[str, Any]:
    """Full Business 360 payload: business, latest score, gates, evidence rows."""
    biz = await session.get(Business, business_id)
    if biz is None:
        return {}

    snap = (
        await session.execute(
            select(ScoreSnapshot)
            .where(ScoreSnapshot.business_id == business_id)
            .order_by(ScoreSnapshot.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    gates: list[GateResultModel] = []
    if snap is not None:
        gates = (
            await session.execute(
                select(GateResultModel).where(GateResultModel.snapshot_id == snap.id)
            )
        ).scalars().all()

    evidence_rows: list[EvidenceRow] = []
    now = (await session.execute(func.statement_timestamp().select())).scalar()
    for ev in (
        await session.execute(
            select(EvidenceEventModel)
            .where(EvidenceEventModel.business_id == business_id)
            .order_by(EvidenceEventModel.observed_at.desc())
        )
    ).scalars():
        age = (now - ev.observed_at).days if now else 0
        evidence_rows.append(
            EvidenceRow(
                signal=ev.signal,
                state=ev.state,
                source=ev.source,
                source_url=ev.source_url,
                age_days=age,
                confidence=ev.confidence,
            )
        )

    audit = (
        await session.execute(
            select(Audit)
            .where(Audit.business_id == business_id)
            .order_by(Audit.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    return {
        "business": biz,
        "snapshot": snap,
        "gates": gates,
        "evidence": evidence_rows,
        "audit": audit,
    }
