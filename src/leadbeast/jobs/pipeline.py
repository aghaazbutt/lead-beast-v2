"""Pipeline stages per Dev Spec §7 — DB-aware.

Each function takes an async SQLAlchemy session and runs one stage, writing
its outputs to the correct tables. Idempotent: rerunning on the same inputs
yields the same rows (uniqueness enforced by source_record.external_id + the
business dedupe key).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.audit.assembler import build_audit
from leadbeast.audit.report import render_audit_html
from leadbeast.core.clock import now
from leadbeast.core.ids import new_id
from leadbeast.core.logging import get_logger
import leadbeast.detectors  # noqa: F401 — register all detectors
from leadbeast.core.models import (
    Audit,
    Business,
    DetectorRun,
    EvidenceEventModel,
    GateResultModel,
    IdentityLink,
    ScoreSnapshot,
    SourceRecord,
)
from leadbeast.detectors.about_page_extractor import AboutPageExtractor
from leadbeast.detectors.ai_site_facts import AiSiteFacts
from leadbeast.detectors.agency.email_capture import EmailCapturePresent
from leadbeast.detectors.agency.ssl_present import SSLPresent
from leadbeast.detectors.base import DetectorContext
from leadbeast.detectors.help_seeking import HelpSeeking
from leadbeast.detectors.hiring_pressure import HiringPressure
from leadbeast.detectors.listing_claimed import ListingClaimed
from leadbeast.detectors.marketing_stack import MarketingStack
from leadbeast.detectors.operating_style import OperatingStyleDetector
from leadbeast.detectors.schema_presence import SchemaPresence
from leadbeast.detectors.site_health import SiteHealth
from leadbeast.detectors.size_estimate import SizeEstimate
from leadbeast.detectors.social_links import SocialLinks
from leadbeast.detectors.trend_review_pace import TrendReviewPace
from leadbeast.detectors.vitality import VitalityDetector
from leadbeast.detectors.google_fetch import GoogleFetch
from leadbeast.detectors.website_contacts import WebsiteContacts
from leadbeast.detectors.website_discovery import WebsiteDiscovery
from leadbeast.detectors.website_presence import WebsitePresence
from leadbeast.detectors.yelp_bbb_discovery import YelpBbbDiscovery
from leadbeast.detectors.website_quality import WebsiteQuality
from leadbeast.evidence.fold import resolve
from leadbeast.evidence.freshness import freshness_for
from leadbeast.identity.compare import compare
from leadbeast.identity.decide import decide
from leadbeast.identity.normalize import normalize
from leadbeast.packs.schema import PackSpec
from leadbeast.scoring.engine import score as score_fn
from leadbeast.scoring.facts import Facts
from leadbeast.sources.base import SourceQuery
from leadbeast.sources.overpass import OverpassSource

logger = get_logger(__name__)


async def _safe_iter(gen):
    """Async-iterate but swallow adapter failures (log + stop)."""
    try:
        async for item in gen:
            yield item
    except Exception as e:
        logger.warning("source.iter_failed", error=str(e))
        return


@dataclass
class PipelineStats:
    source_records: int = 0
    businesses_created: int = 0
    businesses_merged: int = 0
    detectors_run: int = 0
    evidence_events: int = 0
    scored: int = 0
    class_mix: dict[str, int] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.class_mix is None:
            self.class_mix = {"A": 0, "B": 0, "C": 0, "D": 0, "review": 0}


# ---------------------------------------------------------- Stage 1: collect
async def collect_discovery(
    session: AsyncSession,
    *,
    campaign_id: UUID,
    lat: float,
    lng: float,
    radius_km: float = 5.0,
    limit: int = 50,
    categories: list[str] | None = None,
    trade: str | None = None,
) -> int:
    """Discover businesses per spec v1.4 §3: Overture primary → OSM secondary
    → Google Places paid-off backup. Returns total persisted SourceRecord count.
    """
    written = 0

    async def _persist(rec: SourceRecord) -> int:
        # ON CONFLICT DO NOTHING returns -1 rowcount with the async psycopg
        # driver (SQLAlchemy quirk), so use RETURNING to know if we inserted.
        stmt = (
            pg_insert(SourceRecord)
            .values(
                id=rec.id, source=rec.source, external_id=rec.external_id,
                fetched_at=rec.fetched_at, payload=rec.payload,
                campaign_id=campaign_id,
            )
            .on_conflict_do_nothing(index_elements=["source", "external_id"])
            .returning(SourceRecord.id)
        )
        r = await session.execute(stmt)
        return 1 if r.first() is not None else 0

    # Primary: Overture Maps (free bulk Parquet on S3 via DuckDB)
    from leadbeast.sources.overture import OvertureSource
    overture = OvertureSource()
    if overture.enabled():
        try:
            o_gen = overture.fetch(
                SourceQuery(lat=lat, lng=lng, radius_km=radius_km,
                            limit=limit, trade=trade, categories=categories or [])
            )
            o_written = 0
            async for rec in _safe_iter(o_gen):
                o_written += await _persist(rec)
            written += o_written
            logger.info("overture.done", written=o_written, campaign=str(campaign_id))
        except Exception as e:
            logger.warning("overture.failed", error=str(e))

    # Secondary: Overpass / OSM
    source = OverpassSource()
    try:
        gen = source.fetch(
            SourceQuery(lat=lat, lng=lng, radius_km=radius_km,
                        limit=limit, categories=categories or [])
        )
    except Exception as e:
        logger.warning("collect.fetch_setup_failed", error=str(e))
        gen = None

    if gen is not None:
        osm_written = 0
        async for rec in _safe_iter(gen):
            # Concurrent jobs may race on the same OSM node id — let the DB
            # resolve it rather than crashing the batch.
            osm_written += await _persist(rec)
        written += osm_written
        logger.info("overpass.done", written=osm_written, campaign=str(campaign_id))

    logger.info("collect.done", written=written, campaign=str(campaign_id))

    # ---- Hybrid fallback: top up with Google Places if Overpass thin ----
    # Only runs when LB_GOOGLE_PLACES_API_KEY is set (opt-in).
    MIN_OVERPASS_THRESHOLD = 10
    if written < MIN_OVERPASS_THRESHOLD:
        from leadbeast.cost.budget import Budget, BudgetExceeded
        from leadbeast.sources.google_places import GooglePlacesSource, fetch_with_cache

        gsource = GooglePlacesSource()
        if gsource.enabled():
            # Budget check first — one Nearby Search call ≈ 3¢
            try:
                budget = Budget(session)
                res = await budget.reserve(
                    connector_name="google_places",
                    cents=gsource.cost_cents,
                    run_id=str(campaign_id),
                )
            except BudgetExceeded as e:
                logger.warning("google_places.budget_exceeded", error=str(e))
                return written

            try:
                records = await fetch_with_cache(
                    session,
                    SourceQuery(
                        lat=lat, lng=lng, radius_km=radius_km,
                        limit=limit, categories=categories or [],
                        trade=(categories[0].split("=")[-1] if categories else None),
                    ),
                )
                # Concurrent discover jobs for overlapping areas can produce
                # the same Google place_id. Use INSERT ... ON CONFLICT so a
                # duplicate silently loses rather than aborting the whole job.
                google_written = 0
                for rec in records:
                    stmt = (
                        pg_insert(SourceRecord)
                        .values(
                            id=rec.id, source=rec.source, external_id=rec.external_id,
                            fetched_at=rec.fetched_at, payload=rec.payload,
                            campaign_id=campaign_id,
                        )
                        .on_conflict_do_nothing(index_elements=["source", "external_id"])
                        .returning(SourceRecord.id)
                    )
                    r = await session.execute(stmt)
                    if r.first() is not None:
                        google_written += 1
                written += google_written
                # Commit the actual spend only if we hit the Google API (cache hit = 0 spend)
                # The cache lookup logs its own hit marker; we debit the connector either way
                # since on a cache miss we did spend the quota.
                await budget.commit(res, actual_cents=gsource.cost_cents)
                logger.info("google_places.topup", added=google_written, total=written)
            except Exception as e:
                logger.warning("google_places.topup_failed", error=str(e))

    return written


# Backwards-compat: the function used to be called collect_from_overpass
# before Overture was added as the primary source.
collect_from_overpass = collect_discovery


# ---------------------------------------------------------- Stage 2: resolve
async def resolve_identities(session: AsyncSession) -> tuple[int, int]:
    """Convert unresolved SourceRecord rows into Business rows. Returns (new, merged)."""
    unresolved = (
        await session.execute(
            select(SourceRecord).where(SourceRecord.business_id.is_(None))
        )
    ).scalars().all()

    new_biz = 0
    merged = 0
    for rec in unresolved:
        p = rec.payload or {}
        name = p.get("name") or "unknown"
        nrm = normalize(
            name=name,
            phone=p.get("phone"),
            website=p.get("website"),
            address={
                "street": p.get("addr_street"),
                "city": p.get("addr_city"),
                "state": p.get("addr_state"),
                "postcode": p.get("addr_postcode"),
            },
        )

        # Find a merge candidate among existing businesses with shared blocking key
        candidates: list[Business] = (
            await session.execute(select(Business))
        ).scalars().all()

        best: tuple[float, Business | None] = (0.0, None)
        for biz in candidates:
            biz_nrm = normalize(
                name=biz.canonical_name,
                phone=biz.phone_e164,
                website=f"https://{biz.domain}" if biz.domain else None,
                address=biz.address or {},
            )
            cmp = compare(nrm, biz_nrm)
            if cmp.score > best[0]:
                best = (cmp.score, biz)

        decision = decide(type("Dummy", (), {"score": best[0], "reasons": []})())
        if decision.kind == "merge" and best[1] is not None:
            existing = best[1]
            # Enrich the existing row with any field the new payload has that
            # the existing row is missing. Without this, every subsequent
            # scan's richer data was dropped on the floor — the big "domain
            # stays NULL for merged businesses → every draft claims no
            # website" bug.
            if not existing.domain and nrm.domain:
                existing.domain = nrm.domain
                # Phase 2.1 precision gate: domain came from a source's
                # payload (Overture/OSM/CSV), not from a guesser detector.
                # Mark it 'merge_backfill' so the draft/dialer treat it
                # as trustworthy without operator confirmation.
                existing.domain_confirmed_by = "merge_backfill"
            if not existing.phone_e164 and nrm.phone_e164:
                existing.phone_e164 = nrm.phone_e164
            new_lat = p.get("lat")
            new_lng = p.get("lng")
            if existing.lat is None and new_lat is not None and new_lng is not None:
                existing.lat = float(new_lat)
                existing.lng = float(new_lng)
                existing.geocoded_at = now()
                from sqlalchemy import bindparam, text as _text
                await session.execute(
                    _text(
                        "UPDATE business SET geom = ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography "
                        "WHERE id = :id"
                    ).bindparams(
                        bindparam("lat", float(new_lat)),
                        bindparam("lng", float(new_lng)),
                        bindparam("id", existing.id),
                    )
                )
            if not existing.trade:
                existing.trade = (
                    next(iter((p.get("trade_tags") or {}).values()), None)
                    or next(iter(p.get("categories") or []), None)
                )
            rec.business_id = existing.id
            session.add(
                IdentityLink(
                    business_id=existing.id,
                    source_record_id=rec.id,
                    match_score=best[0],
                    rule="auto_merge",
                )
            )
            merged += 1
        else:
            lat_v = p.get("lat")
            lng_v = p.get("lng")
            biz = Business(
                id=new_id(),
                canonical_name=name,
                phone_e164=nrm.phone_e164,
                domain=nrm.domain,
                # Phase 2.1 precision gate: new Business row, domain came
                # directly from the source's payload — trust it (same as
                # Hassan's model does). Discovery detectors DO NOT set
                # this field, so their guessed domains stay NULL.
                domain_confirmed_by=("source_payload" if nrm.domain else None),
                address={
                    "street": nrm.street,
                    "city": nrm.city,
                    "state": nrm.state,
                    "postcode": nrm.postcode,
                },
                # Prefer OSM trade_tags dict ({"shop":"plumber"} → "plumber"),
                # fall back to the first Overture leaf category string from
                # payload.categories, else None. Without the Overture branch
                # every Overture-sourced business had trade=NULL, which broke
                # nearby_peers() (peers query joins on trade equality).
                trade=(
                    next(iter((p.get("trade_tags") or {}).values()), None)
                    or next(iter(p.get("categories") or []), None)
                ),
                lat=lat_v,
                lng=lng_v,
                geocoded_at=now() if lat_v and lng_v else None,
            )
            session.add(biz)
            await session.flush()
            if lat_v is not None and lng_v is not None:
                from sqlalchemy import bindparam, text
                await session.execute(
                    text(
                        "UPDATE business SET geom = ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography "
                        "WHERE id = :id"
                    ).bindparams(
                        bindparam("lat", float(lat_v)),
                        bindparam("lng", float(lng_v)),
                        bindparam("id", biz.id),
                    )
                )
            rec.business_id = biz.id
            session.add(
                IdentityLink(
                    business_id=biz.id,
                    source_record_id=rec.id,
                    match_score=1.0,
                    rule="first_seen",
                )
            )
            new_biz += 1

    await session.flush()
    logger.info("resolve.done", new=new_biz, merged=merged)
    return new_biz, merged


# ---------------------------------------------------------- Stage 3: detect
_DETECTORS = [
    WebsitePresence(),
    # Runs AFTER WebsitePresence so it only fires when the business has no
    # domain at all. Backfills business.domain via a real-browser DDG search.
    WebsiteDiscovery(),
    # Also only fires when domain is still empty; checks the business's Yelp
    # + BBB listing pages for a published website link. Those directories
    # don't captcha-wall EC2 IPs the way Google/DDG do, and SMBs usually
    # have their real URL listed.
    YelpBbbDiscovery(),
    # One Google Search per business — populates has_website (via first
    # organic result), review_count + rating (knowledge panel), hours_present,
    # and listing_claimed (presence/absence of "Claim this business" link).
    # Covers signals the other detectors leave at `unknown` when neither
    # Overture nor the site itself has the data.
    GoogleFetch(),
    # Once a domain is set (by any of the above), scrape /, /contact,
    # /about for emails + phones. Persists Contact rows + backfills
    # business.phone_e164 so the dialer has a real recipient.
    WebsiteContacts(),
    WebsiteQuality(),
    SchemaPresence(),
    MarketingStack(),
    ListingClaimed(),
    VitalityDetector(),
    SizeEstimate(),
    OperatingStyleDetector(),
    EmailCapturePresent(),
    SSLPresent(),
    SocialLinks(),
    HelpSeeking(),
    HiringPressure(),
    AboutPageExtractor(),  # Groq LLM extraction — replaces LinkedIn + YP research tasks
    # Phase 2.2: LLM fallback for owner/years/services/team_size/booking_method
    # — ONLY fires for signals AboutPageExtractor couldn't regex-match. Keeps
    # regex precision + fills the gaps with LLM extraction that cites spans.
    AiSiteFacts(),
    SiteHealth(),          # SSL Labs + PageSpeed + Wayback — Dev Spec S37/S39/S41
]

# Detectors that need the DB session to read historical evidence (ledger-backed).
_DB_DETECTORS = [TrendReviewPace()]


async def detect_signals(session: AsyncSession, *, business_id: UUID) -> int:
    """Run every detector on a business, persist evidence_event rows. Returns event count.

    Two-stage execution so discovery detectors (which write business.domain
    in their own session_scope) actually get picked up by the detectors that
    need the domain:

      Stage 1 — DISCOVERY: WebsiteDiscovery, YelpBbbDiscovery, GoogleFetch.
                These run first and may save business.domain / phone_e164.
      Stage 2 — PROBES: everything else (WebsitePresence, WebsiteContacts,
                WebsiteQuality, SchemaPresence, …). Context is rebuilt from
                the DB after Stage 1 so these see the just-saved domain and
                emit real evidence instead of the empty-domain observed_no.

    Before the split, all 17 detectors ran in one asyncio.gather() with a
    context built once at the top. WebsitePresence always saw ctx.domain =
    NULL and emitted has_website=observed_no even after WebsiteDiscovery
    had just saved the real domain. The draft then said "no website I can
    find" about a business whose site we literally just discovered.
    """
    biz = await session.get(Business, business_id)
    if biz is None:
        return 0

    def _ctx_for(b: Business) -> DetectorContext:
        return DetectorContext(
            business_id=b.id,
            name=b.canonical_name,
            domain=b.domain,
            website=f"https://{b.domain}" if b.domain else None,
            phone_e164=b.phone_e164,
            address=b.address,
            trade=b.trade,
            raw={"osm_tags": {}},
        )

    discovery_names = {"website_discovery", "yelp_bbb_discovery", "google_fetch"}
    discovery_dets = [d for d in _DETECTORS if d.name in discovery_names]
    probe_dets = [d for d in _DETECTORS if d.name not in discovery_names]

    import asyncio

    run_started = now()

    # Stage 1 — discovery may update business.domain in its own session
    ctx = _ctx_for(biz)
    discovery_results = await asyncio.gather(
        *[d.run(ctx) for d in discovery_dets],
        return_exceptions=True,
    )

    # Refresh biz so any domain/phone the discovery detectors committed in
    # their own session_scope() is visible to this one.
    await session.refresh(biz)
    ctx = _ctx_for(biz)

    # Stage 2 — probes with the fresh context
    probe_results = await asyncio.gather(
        *[d.run(ctx) for d in probe_dets],
        return_exceptions=True,
    )

    results = list(discovery_results) + list(probe_results)
    _DETECTORS_ORDERED = list(discovery_dets) + list(probe_dets)

    # DB-session detectors run sequentially after the HTTP ones so their
    # history query sees the fresh evidence rows the pipeline just added.
    db_results = []
    for d in _DB_DETECTORS:
        try:
            db_results.append(await d.run_with_session(ctx, session))  # type: ignore[attr-defined]
        except Exception as e:
            db_results.append(e)
    all_detectors = _DETECTORS_ORDERED + list(_DB_DETECTORS)
    all_results = list(results) + db_results

    total_events = 0
    for d, r in zip(all_detectors, all_results, strict=False):
        if isinstance(r, Exception):
            session.add(
                DetectorRun(
                    business_id=biz.id,
                    detector=d.name,
                    version=d.version,
                    started_at=run_started,
                    ended_at=now(),
                    ok=False,
                    error=str(r)[:500],
                    cost_cents=0,
                )
            )
            continue
        session.add(
            DetectorRun(
                business_id=biz.id,
                detector=d.name,
                version=d.version,
                started_at=run_started,
                ended_at=now(),
                ok=True,
                cost_cents=r.cost_cents,
            )
        )
        for ev in r.events:
            session.add(
                EvidenceEventModel(
                    id=ev.id,
                    business_id=ev.business_id,
                    signal=ev.signal,
                    state=ev.state,
                    value=ev.value,
                    source=ev.source,
                    source_url=str(ev.source_url) if ev.source_url else None,
                    span=ev.span,
                    observed_at=ev.observed_at,
                    detector=ev.detector,
                    detector_version=ev.detector_version,
                    confidence=ev.confidence,
                )
            )
            total_events += 1
    await session.flush()
    return total_events


# ---------------------------------------------------------- Stage 4: score
async def score_business(
    session: AsyncSession,
    *,
    business_id: UUID,
    campaign_id: UUID,
    pack: PackSpec,
) -> ScoreSnapshot | None:
    """Fold evidence, call score(), persist ScoreSnapshot + GateResult rows."""
    rows = (
        await session.execute(
            select(EvidenceEventModel).where(EvidenceEventModel.business_id == business_id)
        )
    ).scalars().all()
    if not rows:
        return None

    from leadbeast.domain.evidence import EvidenceEvent

    events_by_signal: dict[str, list[EvidenceEvent]] = defaultdict(list)
    for row in rows:
        try:
            events_by_signal[row.signal].append(
                EvidenceEvent(
                    id=row.id,
                    business_id=row.business_id,
                    signal=row.signal,
                    state=row.state,  # type: ignore[arg-type]
                    value=row.value,
                    source=row.source,
                    source_url=row.source_url,
                    span=row.span,
                    observed_at=row.observed_at,
                    detector=row.detector,
                    detector_version=row.detector_version,
                    confidence=row.confidence,  # type: ignore[arg-type]
                    supersedes_id=row.supersedes_id,
                )
            )
        except Exception:
            continue

    now_ts = now()
    resolved = {
        sig: resolve(evs, window=freshness_for(sig), now=now_ts)
        for sig, evs in events_by_signal.items()
    }

    vitality_count = sum(
        1 for r in resolved.values()
        if r.signal in ("open_status", "has_website", "recent_activity", "licence_active")
        and r.state in ("observed_yes", "manually_verified")
    )

    biz = await session.get(Business, business_id)
    has_contact = bool(biz and (biz.phone_e164 or biz.domain))

    facts = Facts(
        business_id=business_id,
        resolved=resolved,
        vitality_signals_present=vitality_count,
        service_fit=80.0,
        winnability=70.0,
        has_usable_contact=has_contact,
    )
    result = score_fn(facts, pack, campaign_id=campaign_id)

    # DB check constraint score_cls_enum only allows A/B/C/D/review. The
    # scoring engine emits "R" for a failed gate (and the enum/UI accepts
    # both). Translate at the persistence boundary so every reprocess
    # doesn't silently roll back on the INSERT. Was the root cause of
    # "evidence never refreshes after re-process" across every business.
    cls_for_db = "review" if result.cls == "R" else result.cls
    snap = ScoreSnapshot(
        business_id=business_id,
        campaign_id=campaign_id,
        pack_version=pack.version,
        need=result.need,
        ability=result.ability,
        timing=result.timing,
        reach=result.reach,
        coverage=result.coverage,
        confidence=result.confidence,
        total=result.total,
        cls=cls_for_db,
        reasons=[r.model_dump(mode="json") for r in result.reasons],
        gap_types=sorted(result.gap_types),
    )
    session.add(snap)
    await session.flush()
    for g in result.gates:
        session.add(
            GateResultModel(
                snapshot_id=snap.id,
                gate=g.gate,
                passed=g.passed,
                value=g.value,
                threshold=g.threshold,
                reason=g.reason,
            )
        )

    # Build + persist the audit
    audit_report = build_audit(
        business_id=business_id,
        business_name=biz.canonical_name if biz else "unknown",
        facts=facts,
        monthly_fee=149.0,
        customer_value_low=357.0,
        customer_value_high=745.0,
    )
    session.add(
        Audit(
            business_id=business_id,
            snapshot_id=snap.id,
            findings=[
                {
                    "signal": f.signal,
                    "state": f.state,
                    "source": f.source,
                    "source_url": f.source_url,
                }
                for f in audit_report.findings
            ],
            peer_set=audit_report.peers,
            payback={"low": audit_report.payback_range[0], "high": audit_report.payback_range[1]},
            report_path=None,
        )
    )
    await session.flush()
    return snap


# ---------------------------------------------------------- Convenience
async def discover_only(
    session: AsyncSession,
    *,
    campaign_id: UUID,
    lat: float,
    lng: float,
    radius_km: float,
    limit: int = 30,
    categories: list[str] | None = None,
    create_research_tasks: bool = True,
    area_label: str | None = None,
) -> tuple[int, int, int, list[UUID]]:
    """Stage 1 only: collect + resolve identities. Also creates manual-source
    research tasks per new business (Yelp, Yellow Pages, BBB, LinkedIn, Facebook).
    """
    # Infer trade for Overture category filtering from the first category filter.
    trade_hint: str | None = None
    if categories:
        trade_hint = categories[0].split("=")[-1] if "=" in categories[0] else categories[0]
    source_records = await collect_discovery(
        session, campaign_id=campaign_id, lat=lat, lng=lng,
        radius_km=radius_km, limit=limit, categories=categories, trade=trade_hint,
    )
    new_biz, merged = await resolve_identities(session)
    unscored = (
        await session.execute(
            select(Business.id).outerjoin(ScoreSnapshot, ScoreSnapshot.business_id == Business.id)
            .where(ScoreSnapshot.id.is_(None))
        )
    ).scalars().all()

    # Create research tasks for each newly discovered business so a human
    # can enrich them from Yelp/YP/BBB/LinkedIn/Facebook.
    if create_research_tasks and unscored:
        from leadbeast.research.tasks import create_tasks_for_business
        for bid in unscored:
            biz = await session.get(Business, bid)
            if biz is None:
                continue
            await create_tasks_for_business(
                session, business_id=bid,
                name=biz.canonical_name,
                trade=biz.trade,
                area=area_label,
            )

    return source_records, new_biz, merged, list(unscored)


async def process_business(
    session: AsyncSession,
    *,
    business_id: UUID,
    campaign_id: UUID,
    pack: PackSpec,
) -> tuple[int, ScoreSnapshot | None]:
    """Stage 2.5+3+4+5+6 for ONE business:
    enrich domain → detect → fold → score → audit → persist draft.
    Returns (evidence_events_added, snapshot | None).
    """
    # Stage 2.5: if the business has no domain, try Places Details (~0.2¢).
    biz_row = await session.get(Business, business_id)
    if biz_row is not None and not biz_row.domain:
        try:
            from leadbeast.sources.places_details import enrich_business_domains
            await enrich_business_domains(session, business_id=business_id)
            await session.refresh(biz_row)
        except Exception as e:
            logger.warning("process_business.enrich_failed",
                           business=str(business_id), error=str(e))

    n = await detect_signals(session, business_id=business_id)
    snap = await score_business(
        session, business_id=business_id, campaign_id=campaign_id, pack=pack,
    )
    # Stage 6: generate + persist draft for Class A/B/review.
    if snap is not None and snap.cls in ("A", "B", "review"):
        try:
            await _persist_draft(
                session, business_id=business_id,
                campaign_id=campaign_id, pack=pack,
            )
        except Exception as e:
            logger.warning("draft.persist_failed",
                           business=str(business_id), error=str(e))
    return n, snap


async def _persist_draft(
    session: AsyncSession, *,
    business_id: UUID, campaign_id: UUID, pack: PackSpec,
) -> None:
    """Build a draft via outreach.drafts.draft_opener and persist as an outreach_draft row."""
    from leadbeast.core.config import get_settings
    from leadbeast.core.models import Contact as ContactModel, OutreachDraftModel
    from leadbeast.domain.business import Business as BusinessDomain
    from leadbeast.outreach.drafts import draft_opener
    from leadbeast.scoring.builder import build_facts

    biz_row = await session.get(Business, business_id)
    if biz_row is None:
        return

    biz_dom = BusinessDomain(
        id=biz_row.id,
        canonical_name=biz_row.canonical_name,
        phone_e164=biz_row.phone_e164,
        domain=biz_row.domain,
        address=biz_row.address,
        trade=biz_row.trade,
        size_band=biz_row.size_band or "unknown",
        operating_style=biz_row.operating_style or "unknown",
        status=biz_row.status,
    )

    contact_row = (await session.execute(
        select(ContactModel).where(ContactModel.business_id == business_id).limit(1)
    )).scalar_one_or_none()
    contact_dom = None
    if contact_row is not None:
        from leadbeast.domain.business import Contact as ContactDomain
        try:
            contact_dom = ContactDomain(
                id=contact_row.id, business_id=contact_row.business_id,
                name=contact_row.name, role=contact_row.role,
                email=contact_row.email, phone_e164=contact_row.phone_e164,
                channel_pref=contact_row.channel_pref,
                contact_type=contact_row.contact_type,
                confidence=float(contact_row.confidence),
                verified_at=contact_row.verified_at,
                source_url=contact_row.source_url,
            )
        except Exception:
            contact_dom = None

    facts = await build_facts(session, business_id=business_id)
    snap_row = (await session.execute(
        select(ScoreSnapshot).where(ScoreSnapshot.business_id == business_id)
        .order_by(ScoreSnapshot.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    if snap_row is None:
        return

    from leadbeast.domain.score import ScoreResult
    score_result = ScoreResult(
        business_id=business_id, campaign_id=campaign_id,
        pack_version=snap_row.pack_version,
        need=float(snap_row.need), ability=float(snap_row.ability),
        timing=float(snap_row.timing), reach=float(snap_row.reach),
        coverage=snap_row.coverage or {}, confidence=snap_row.confidence,
        total=float(snap_row.total), cls=snap_row.cls,
    )

    operator = get_settings().operator_name or "the LeadBeast team"
    result = draft_opener(
        business=biz_dom, resolved=facts.resolved, score=score_result,
        contact=contact_dom, operator_name=operator,
        campaign_id=campaign_id, trade_label=biz_row.trade,
    )
    if result.draft is None:
        return
    session.add(OutreachDraftModel(
        id=result.draft.id,
        business_id=result.draft.business_id,
        campaign_id=result.draft.campaign_id,
        channel=result.draft.channel,
        subject=result.draft.subject,
        body=result.draft.body,
        cited_evidence_ids=list(result.draft.cited_evidence_ids),
        status=result.draft.status,
        created_at=result.draft.created_at,
    ))
    await session.flush()


async def full_pipeline(
    session: AsyncSession,
    *,
    campaign_id: UUID,
    lat: float,
    lng: float,
    radius_km: float,
    pack: PackSpec,
    limit: int = 30,
    categories: list[str] | None = None,
) -> PipelineStats:
    """Convenience: discover + process every new business. Still used by CLI."""
    stats = PipelineStats()

    sr, nb, merged, _ = await discover_only(
        session, campaign_id=campaign_id, lat=lat, lng=lng,
        radius_km=radius_km, limit=limit, categories=categories,
    )
    stats.source_records = sr
    stats.businesses_created = nb
    stats.businesses_merged = merged

    businesses = (await session.execute(select(Business))).scalars().all()
    for biz in businesses:
        n, snap = await process_business(
            session, business_id=biz.id, campaign_id=campaign_id, pack=pack,
        )
        stats.evidence_events += n
        stats.detectors_run += len(_DETECTORS)
        if snap is not None:
            stats.scored += 1
            stats.class_mix[snap.cls] = stats.class_mix.get(snap.cls, 0) + 1

    return stats
