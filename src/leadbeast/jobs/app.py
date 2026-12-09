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


@procrastinate_app.task(name="evaluate_watches", queue="alerts")
async def evaluate_watches_task() -> dict:
    """Walk enabled watches, fire notifications for new matches. Idempotent per watch+dedupe_key."""
    from leadbeast.alerts.evaluator import evaluate_all_watches
    from leadbeast.core.db import session_scope

    async with session_scope() as s:
        stats = await evaluate_all_watches(s)
    return stats
