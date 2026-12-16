"""Procrastinate app + background tasks.

Why Procrastinate: PostgreSQL-backed job queue — no Redis, no separate broker,
same DB as our evidence ledger so a crashed worker leaves a visible row. Tasks
are idempotent on `(business_id, campaign_id, run_id)` so a retry replays
cleanly.

Deploy wiring:
- `leadbeast worker` starts a worker that runs tasks from the default queue
- `leadbeast scheduler` starts the periodic scheduler (empty today, hook ready)
- compose.yaml runs one container for each
"""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from procrastinate import App, PsycopgConnector

from leadbeast.core.config import get_settings
from leadbeast.core.logging import get_logger

logger = get_logger(__name__)


def _make_connector() -> PsycopgConnector:
    s = get_settings()
    # Procrastinate wants plain psycopg kwargs (no SQLAlchemy dialect prefix).
    # database_url is a PostgresDsn, not a SecretStr — str() gives the connstring.
    url = str(s.database_url)
    url = url.replace("postgresql+psycopg://", "postgresql://")
    return PsycopgConnector(conninfo=url)


procrastinate_app = App(connector=_make_connector())


# ------------------------- Tasks --------------------------------------------

@procrastinate_app.task(name="process_business", queue="pipeline")
async def process_business_task(business_id: str, campaign_id: str, pack_dir: str) -> dict:
    """Run detect + score + draft for one business, then return a short summary."""
    from leadbeast.core.db import session_scope
    from leadbeast.jobs.pipeline import process_business
    from leadbeast.packs.loader import load_pack

    pack = load_pack(Path(pack_dir))
    async with session_scope() as s:
        n_events, snap = await process_business(
            s, business_id=UUID(business_id),
            campaign_id=UUID(campaign_id), pack=pack,
        )
    return {
        "business_id": business_id,
        "evidence_events": n_events,
        "scored": snap is not None,
        "cls": snap.cls if snap else None,
        "total": float(snap.total) if snap else None,
    }


@procrastinate_app.task(name="process_campaign", queue="pipeline")
async def process_campaign_task(campaign_id: str, pack_dir: str) -> dict:
    """Fan out process_business over every unprocessed business in a campaign."""
    from sqlalchemy import select

    from leadbeast.api.campaigns import unprocessed_business_ids
    from leadbeast.core.db import session_scope
    from leadbeast.core.models import Campaign

    async with session_scope() as s:
        camp = await s.get(Campaign, UUID(campaign_id))
        if camp is None:
            return {"error": "campaign_not_found"}
        ids = await unprocessed_business_ids(s, campaign_id=UUID(campaign_id))

    enqueued = 0
    for bid in ids:
        await process_business_task.defer_async(
            business_id=str(bid),
            campaign_id=campaign_id,
            pack_dir=pack_dir,
        )
        enqueued += 1
    return {"campaign_id": campaign_id, "enqueued": enqueued}


@procrastinate_app.task(name="sweep_unprocessed", queue="pipeline")
async def sweep_unprocessed_task(pack_dir: str = "packs/visibility_gap") -> dict:
    """Walk every campaign, enqueue process_business for its unscored businesses.

    Scheduler fires this on an interval so a stuck campaign (geocode failed,
    worker crashed mid-fanout, operator never clicked Process) heals itself
    without a UI action. Idempotent: process_business is a no-op when a
    snapshot already exists for (business, campaign).
    """
    from sqlalchemy import distinct, select as _select

    from leadbeast.core.db import session_scope
    from leadbeast.core.models import Campaign, ScoreSnapshot, SourceRecord

    enqueued_per_campaign: dict[str, int] = {}
    async with session_scope() as s:
        active_campaigns = (await s.execute(
            _select(Campaign.id).where(Campaign.status.notin_(["deleted", "paused"]))
        )).scalars().all()

        for camp_id in active_campaigns:
            already_scored = set((await s.execute(
                _select(ScoreSnapshot.business_id)
                .where(ScoreSnapshot.campaign_id == camp_id)
            )).scalars().all())
            unprocessed = [
                bid for bid in (await s.execute(
                    _select(distinct(SourceRecord.business_id)).where(
                        SourceRecord.campaign_id == camp_id,
                        SourceRecord.business_id.isnot(None),
                    )
                )).scalars().all()
                if bid not in already_scored
            ]
            if unprocessed:
                for bid in unprocessed:
                    await process_business_task.defer_async(
                        business_id=str(bid),
                        campaign_id=str(camp_id),
                        pack_dir=pack_dir,
                    )
                enqueued_per_campaign[str(camp_id)] = len(unprocessed)

    total = sum(enqueued_per_campaign.values())
    logger.info("sweep_unprocessed.done", total=total, campaigns=len(enqueued_per_campaign))
    return {"total_enqueued": total, "per_campaign": enqueued_per_campaign}


@procrastinate_app.task(name="evaluate_watches", queue="alerts")
async def evaluate_watches_task() -> dict:
    """Walk enabled watches, fire notifications for new matches. Idempotent per watch+dedupe_key."""
    from leadbeast.alerts.evaluator import evaluate_all_watches
    from leadbeast.core.db import session_scope

    async with session_scope() as s:
        stats = await evaluate_all_watches(s)
    return stats


@procrastinate_app.task(name="import_prospect_upload", queue="pipeline")
async def import_prospect_upload_task(upload_id: str, pack_dir: str = "packs/visibility_gap") -> dict:
    """Walk ProspectListRow rows for the upload, create a Campaign + Business
    per row, then enqueue process_business for each so the normal pipeline
    (enrichment → detectors → score → draft) runs.
    """
    from sqlalchemy import select as _select
    from leadbeast.core.db import session_scope
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import (
        Business, Campaign, Offer, Pack as PackRow,
        ProspectListRow, ProspectListUpload, SourceRecord,
    )
    from leadbeast.identity.normalize import normalize

    created_biz = 0
    enqueued = 0
    campaign_id_str = ""

    async with session_scope() as s:
        upload = await s.get(ProspectListUpload, UUID(upload_id))
        if upload is None:
            return {"error": "upload_not_found"}

        offer = (await s.execute(_select(Offer))).scalars().first()
        pack_row = (await s.execute(_select(PackRow).limit(1))).scalars().first()
        if offer is None or pack_row is None:
            return {"error": "seeded_offer_or_pack_missing"}

        campaign = Campaign(
            id=new_id(), offer_id=offer.id, pack_id=pack_row.id,
            name=f"CSV import: {upload.label or 'untitled'}",
            area=(upload.label or "csv"),
            size_min=1, size_max=25, status="discovering",
        )
        s.add(campaign); await s.flush()
        campaign_id_str = str(campaign.id)

        rows = (await s.execute(
            _select(ProspectListRow).where(ProspectListRow.upload_id == upload.id)
        )).scalars().all()
        for r in rows:
            if not r.name:
                continue
            nrm = normalize(
                name=r.name, phone=r.phone, website=r.website,
                address={"city": r.city, "state": r.state},
            )
            biz = Business(
                id=new_id(), canonical_name=r.name,
                phone_e164=nrm.phone_e164, domain=nrm.domain,
                address={"city": r.city, "state": r.state},
                trade=r.trade,
            )
            s.add(biz); await s.flush()
            s.add(SourceRecord(
                id=new_id(), source="S_CSV_UPLOAD",
                external_id=f"{upload.id}:{r.id}",
                payload={"label": upload.label, "name": r.name,
                         "phone": r.phone, "website": r.website},
                business_id=biz.id, campaign_id=campaign.id,
            ))
            r.processed_business_id = biz.id
            r.status = "imported"
            created_biz += 1
        upload.status = "imported"
        campaign.status = "discovered"
        await s.flush()

    # Fan out process_business — one Procrastinate task per business
    from leadbeast.jobs.app import process_business_task as _pbt
    for r_bid in [b_id for b_id in [str(x.processed_business_id) for x in rows if x.processed_business_id]]:
        await _pbt.defer_async(
            business_id=r_bid, campaign_id=campaign_id_str, pack_dir=pack_dir,
        )
        enqueued += 1
    return {
        "upload_id": upload_id,
        "campaign_id": campaign_id_str,
        "businesses_created": created_biz,
        "tasks_enqueued": enqueued,
    }


@procrastinate_app.task(name="discover_campaign", queue="pipeline")
async def discover_campaign_task(
    campaign_id: str,
    lat: float,
    lng: float,
    radius_km: float = 5.0,
    limit: int = 20,
    trade: str | None = None,
    area_label: str | None = None,
) -> dict:
    """Run Stage 1 discovery + auto-chain into per-business processing.

    Before this change the task stopped at status='discovered' and the
    operator had to click "Process this campaign" (or wait up to 15 min
    for the sweep_unprocessed safety net). Now when discovery writes N
    new Business rows, we enqueue one process_business_task per business
    before returning, so the pipeline runs end-to-end on a single
    "+ New campaign" click.

    Status flow: draft → discovering → discovered → processing → completed
      - discovering: Stage 1 running
      - discovered: source records written, businesses resolved, no scoring yet
      - processing: at least one process_business_task enqueued
      - completed: set when the last process_business_task for this campaign finishes
                   (future work — for now processing stays until sweep notices)
    """
    from sqlalchemy import select as _select

    from leadbeast.core.db import session_scope
    from leadbeast.core.models import Campaign
    from leadbeast.jobs.pipeline import discover_only

    categories = None
    if trade:
        categories = [f"shop={trade}"]

    async with session_scope() as s:
        camp = await s.get(Campaign, UUID(campaign_id))
        if camp is None:
            return {"error": "campaign_not_found", "campaign_id": campaign_id}
        camp.status = "discovering"
        await s.flush()
        src, new, merged, ids = await discover_only(
            s, campaign_id=UUID(campaign_id),
            lat=lat, lng=lng, radius_km=radius_km, limit=limit,
            categories=categories, area_label=area_label,
        )
        camp.status = "discovered"

    # Auto-chain: enqueue one process_business_task per newly discovered
    # business so the Opportunities page fills in without a second click.
    enqueued = 0
    for bid in ids:
        try:
            await process_business_task.defer_async(
                business_id=str(bid),
                campaign_id=campaign_id,
                pack_dir="packs/visibility_gap",
            )
            enqueued += 1
        except Exception as e:
            logger.warning("discover_chain.enqueue_failed",
                           campaign_id=campaign_id,
                           business_id=str(bid), error=str(e))

    if enqueued > 0:
        async with session_scope() as s:
            camp = await s.get(Campaign, UUID(campaign_id))
            if camp is not None:
                camp.status = "processing"
        logger.info("discover_chain.enqueued",
                    campaign_id=campaign_id, count=enqueued)

    return {
        "campaign_id": campaign_id,
        "source_records": src,
        "new_businesses": new,
        "merged": merged,
        "discovered_ids": [str(i) for i in ids],
        "processing_enqueued": enqueued,
    }
