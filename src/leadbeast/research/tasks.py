"""Research task service — create, list, complete.

Each task has:
- source_id: the S-id (S01 Yellow Pages, S02 Yelp, S13 LinkedIn, ...)
- business_id: the business this task is about
- task_type + reason + instruction + direct URL
- outcome: one of Verified / Estimated / Not_observed / Unknown /
  Requires_client_authorization / Restricted
- evidence: {quote: ..., url: ..., confidence: high|medium|low}
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.clock import now
from leadbeast.core.ids import new_id
from leadbeast.core.logging import get_logger
from leadbeast.core.models import Business, EvidenceEventModel, ResearchTask

logger = get_logger(__name__)


# Which manual sources produce tasks per discovered business, with the
# instruction + URL template + the signal the researcher's finding feeds.
_TASK_RECIPES: dict[str, dict[str, str]] = {
    "S01": {
        "name": "Yellow Pages",
        "url_tpl": "https://www.yellowpages.com/search?search_terms={trade}&geo_location_terms={area}",
        "instruction": "Find {name} in the Yellow Pages listing. Record whether their listing is complete (website + phone + address). Outcome options: Verified (full listing) / Estimated (partial) / Not observed.",
        "feeds_signal": "yp_listing_complete",
    },
    "S02": {
        "name": "Yelp",
        "url_tpl": "https://www.yelp.com/search?find_desc={trade}&find_loc={area}",
        "instruction": "Find {name} on Yelp. Record star rating, review count, and whether the owner has responded to any reviews in the last 30 days.",
        "feeds_signal": "yelp_review_response_rate",
    },
    "S03": {
        "name": "Better Business Bureau",
        "url_tpl": "https://www.bbb.org/search?find_country=USA&find_loc={area}&find_text={name}",
        "instruction": "Look up {name} on BBB. Record BBB rating (A+ to F), accreditation status, and complaint count in the last 12 months.",
        "feeds_signal": "bbb_rating",
    },
    "S13": {
        "name": "LinkedIn Company",
        "url_tpl": "https://www.linkedin.com/search/results/companies/?keywords={name}",
        "instruction": "Find {name}'s LinkedIn Company page. Record employee count range and whether an owner / decision-maker is listed.",
        "feeds_signal": "linkedin_owner_identified",
    },
    "S14": {
        "name": "Facebook",
        "url_tpl": "https://www.facebook.com/search/pages/?q={name}",
        "instruction": "Find {name}'s Facebook Page. Record last-post date and follower count.",
        "feeds_signal": "facebook_last_post_age",
    },
    "S26": {
        "name": "Indeed Jobs",
        "url_tpl": "https://www.indeed.com/jobs?q={name}&l={area}",
        "instruction": "Check if {name} has active job posts on Indeed — hiring is a growth / capacity-pressure signal.",
        "feeds_signal": "active_hiring_posts",
    },
    "S33": {
        "name": "Meta Ad Library",
        "url_tpl": "https://www.facebook.com/ads/library/?ad_type=all&country=US&q={name}",
        "instruction": "Search {name} in the Meta Ad Library. Record active ad count. Absence = 'Not observed', never 'No Ads'.",
        "feeds_signal": "meta_ads_active",
    },
}


@dataclass
class TaskRow:
    id: str
    business_id: str
    business_name: str
    source_id: str
    source_name: str
    url: str
    instruction: str
    reason: str
    status: str
    outcome: str | None
    created_at: datetime


async def create_tasks_for_business(
    session: AsyncSession,
    *,
    business_id: UUID,
    name: str,
    trade: str | None,
    area: str | None,
    source_ids: list[str] | None = None,
) -> int:
    """Create a research task per manual source for this business.

    `source_ids` defaults to the top-5 (YP, Yelp, BBB, LinkedIn, Facebook).
    Returns the number of tasks created (idempotent — skips existing ones).
    """
    source_ids = source_ids or ["S01", "S02", "S03", "S13", "S14"]
    # Safe template params
    args = {
        "name": name.replace(" ", "+"),
        "trade": (trade or "services").replace(" ", "+"),
        "area": (area or "US").replace(" ", "+").replace(",", "%2C"),
    }
    created = 0
    for sid in source_ids:
        recipe = _TASK_RECIPES.get(sid)
        if not recipe:
            continue
        # Already have an open task for this (business, source)?
        existing = (await session.execute(
            select(ResearchTask).where(
                ResearchTask.business_id == business_id,
                ResearchTask.source_id == sid,
                ResearchTask.status.in_(["pending", "assigned"]),
            )
        )).scalar_one_or_none()
        if existing:
            continue
        url = recipe["url_tpl"].format(**args)
        reason = f"Manual-only source — {recipe['name']} data enriches {recipe['feeds_signal']}"
        session.add(ResearchTask(
            id=new_id(),
            business_id=business_id,
            source_id=sid,
            task_type="discover_prospect_data",
            reason=reason,
            instruction=recipe["instruction"].format(name=name),
            status="pending",
            evidence={"url_opened": url},
        ))
        created += 1
    await session.flush()
    return created


async def list_tasks(
    session: AsyncSession, *, status: str | None = "pending", limit: int = 100
) -> list[TaskRow]:
    stmt = (
        select(ResearchTask, Business)
        .join(Business, Business.id == ResearchTask.business_id)
        .order_by(ResearchTask.created_at.desc())
        .limit(limit)
    )
    if status:
        stmt = stmt.where(ResearchTask.status == status)
    rows = (await session.execute(stmt)).all()
    out: list[TaskRow] = []
    for t, b in rows:
        recipe = _TASK_RECIPES.get(t.source_id, {})
        url = (t.evidence or {}).get("url_opened") if isinstance(t.evidence, dict) else None
        out.append(TaskRow(
            id=str(t.id),
            business_id=str(t.business_id) if t.business_id else "",
            business_name=b.canonical_name,
            source_id=t.source_id,
            source_name=recipe.get("name", t.source_id),
            url=url or "",
            instruction=t.instruction,
            reason=t.reason,
            status=t.status,
            outcome=t.outcome,
            created_at=t.created_at,
        ))
    return out


async def task_detail(session: AsyncSession, *, task_id: UUID) -> dict[str, Any] | None:
    t = await session.get(ResearchTask, task_id)
    if t is None:
        return None
    biz = await session.get(Business, t.business_id) if t.business_id else None
    recipe = _TASK_RECIPES.get(t.source_id, {})
    url = (t.evidence or {}).get("url_opened") if isinstance(t.evidence, dict) else None
    return {
        "id": str(t.id),
        "business_id": str(t.business_id) if t.business_id else None,
        "business_name": biz.canonical_name if biz else "—",
        "business_trade": biz.trade if biz else None,
        "source_id": t.source_id,
        "source_name": recipe.get("name", t.source_id),
        "feeds_signal": recipe.get("feeds_signal", "manual_check"),
        "url": url or "",
        "instruction": t.instruction,
        "reason": t.reason,
        "status": t.status,
        "outcome": t.outcome,
        "evidence": t.evidence or {},
        "created_at": t.created_at,
        "completed_at": t.completed_at,
    }


# Allowed outcome values per Dev Spec §19 / Agentic v1.1 §7
VALID_OUTCOMES: set[str] = {
    "verified", "estimated", "not_observed", "unknown",
    "requires_client_authorization", "restricted_do_not_store",
}


async def submit_task(
    session: AsyncSession,
    *,
    task_id: UUID,
    outcome: str,
    value: str,
    source_url: str,
    confidence: str = "medium",
    researcher_id: str = "web_user",
) -> bool:
    """Record the researcher's finding, update task, and append evidence_event."""
    if outcome not in VALID_OUTCOMES:
        return False
    t = await session.get(ResearchTask, task_id)
    if t is None:
        return False
    recipe = _TASK_RECIPES.get(t.source_id, {})

    # Update the task row
    t.outcome = outcome
    t.status = "completed"
    t.completed_at = now()
    t.evidence = {
        **(t.evidence or {}),
        "value": value,
        "source_url": source_url,
        "confidence": confidence,
        "researcher_id": researcher_id,
    }

    # Append the manually-verified evidence into evidence_event so it feeds scoring.
    if t.business_id and outcome in ("verified", "estimated") and value:
        state = "manually_verified" if outcome == "verified" else "inferred"
        session.add(EvidenceEventModel(
            id=new_id(),
            business_id=t.business_id,
            signal=recipe.get("feeds_signal", "manual_research"),
            state=state,
            value={"value": value, "outcome": outcome},
            source=f"research_task:{t.source_id}",
            source_url=source_url,
            span=value[:200] if state == "inferred" else None,
            observed_at=now(),
            detector="human_researcher",
            detector_version="1",
            confidence=confidence,
        ))
    await session.flush()
    return True


async def task_counts(session: AsyncSession) -> dict[str, int]:
    rows = (await session.execute(
        select(ResearchTask.status, func.count())
        .group_by(ResearchTask.status)
    )).all()
    return {status: int(n) for status, n in rows}
