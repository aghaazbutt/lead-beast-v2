"""Skill profile matcher — Dev Spec §23.

A profile matches a business when look_for signals are "gaps" on that
business (state == observed_no OR not_detected). Returns a 0..1 match
ratio so UI can rank + show how many of N criteria hit.

Kept off the critical scoring path for now — this is a read-side view
(Business 360 "Matches X profiles", /skill-profiles/{id} "Businesses
matching"). Full scoring-boost wiring would require a new column on
score_snapshot, which is a bigger lift.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.models import (
    Business,
    EvidenceEventModel,
    ScoreSnapshot,
    SkillProfile,
)


# Aliases: what "no_X" means in look_for maps to a signal + the gap state.
# Users write "no_website" but the actual signal is "has_website" in state "observed_no".
_GAP_ALIASES = {
    "no_website": ("has_website", {"observed_no", "not_detected"}),
    "no_schema": ("schema_presence", {"observed_no", "not_detected"}),
    "no_ssl": ("ssl_present", {"observed_no"}),
    "no_mobile": ("mobile_friendly", {"observed_no"}),
    "no_social": ("social_presence", {"observed_no", "not_detected"}),
    "no_email_capture": ("email_capture_present", {"observed_no"}),
    "no_listing_claimed": ("listing_claimed", {"observed_no", "not_detected"}),
    "no_chatbot": ("chatbot_present", {"observed_no", "not_detected"}),
    "no_analytics": ("analytics_tracking_present", {"observed_no", "not_detected"}),
    "no_booking_widget": ("booking_widget", {"observed_no", "not_detected"}),
    "no_blog_activity": ("blog_activity_gap", {"observed_yes"}),  # signal yes = gap
    "slow_load": ("load_time", {"observed_no"}),
    "hiring_pressure": ("hiring_pressure", {"observed_yes"}),  # yes = pressure present
    "help_seeking": ("help_seeking", {"observed_yes"}),
}


@dataclass
class ProfileMatch:
    profile_id: str
    profile_label: str
    matched_signals: list[str]
    total_signals: int

    @property
    def ratio(self) -> float:
        return len(self.matched_signals) / max(1, self.total_signals)


async def _latest_facts_for_business(
    session: AsyncSession, *, business_id: UUID
) -> dict[str, str]:
    """signal -> latest state for a business."""
    rows = (await session.execute(
        select(EvidenceEventModel.signal, EvidenceEventModel.state)
        .where(EvidenceEventModel.business_id == business_id)
        .order_by(EvidenceEventModel.observed_at.desc())
    )).all()
    out: dict[str, str] = {}
    for sig, st in rows:
        if sig not in out:
            out[sig] = st
    return out


def _profile_matches(profile_look_for: list[str], facts: dict[str, str]) -> list[str]:
    """Return the look_for entries that are satisfied by facts (business is a gap)."""
    matched = []
    for criterion in profile_look_for:
        if criterion in _GAP_ALIASES:
            signal, gap_states = _GAP_ALIASES[criterion]
            if facts.get(signal) in gap_states:
                matched.append(criterion)
        else:
            # Unknown criterion — check if the exact signal name + state=observed_no is present
            if facts.get(criterion) in {"observed_no", "not_detected"}:
                matched.append(criterion)
    return matched


async def matches_for_business(
    session: AsyncSession, *, business_id: UUID, min_ratio: float = 0.33
) -> list[ProfileMatch]:
    """All skill profiles that this business satisfies at least min_ratio."""
    facts = await _latest_facts_for_business(session, business_id=business_id)
    profiles = (await session.execute(
        select(SkillProfile).where(SkillProfile.archived_at.is_(None))
    )).scalars().all()

    out: list[ProfileMatch] = []
    for p in profiles:
        look_for = p.look_for or []
        if not look_for:
            continue
        matched = _profile_matches(look_for, facts)
        pm = ProfileMatch(
            profile_id=str(p.id),
            profile_label=p.label,
            matched_signals=matched,
            total_signals=len(look_for),
        )
        if pm.ratio >= min_ratio:
            out.append(pm)
    out.sort(key=lambda x: -x.ratio)
    return out


async def businesses_matching_profile(
    session: AsyncSession, *, profile_id: UUID, min_ratio: float = 0.33, limit: int = 50
) -> list[dict[str, Any]]:
    """All businesses whose latest evidence satisfies at least min_ratio of this profile's look_for."""
    p = await session.get(SkillProfile, profile_id)
    if p is None:
        return []
    look_for = p.look_for or []
    if not look_for:
        return []

    # Pull businesses that have a score snapshot (focusing on scored ones)
    latest_snaps = (await session.execute(
        select(ScoreSnapshot.business_id, func.max(ScoreSnapshot.created_at).label("latest"))
        .group_by(ScoreSnapshot.business_id)
    )).all()

    results = []
    for bid, _ in latest_snaps:
        facts = await _latest_facts_for_business(session, business_id=bid)
        matched = _profile_matches(look_for, facts)
        ratio = len(matched) / len(look_for)
        if ratio < min_ratio:
            continue
        biz = await session.get(Business, bid)
        snap = (await session.execute(
            select(ScoreSnapshot).where(ScoreSnapshot.business_id == bid)
            .order_by(ScoreSnapshot.created_at.desc()).limit(1)
        )).scalar_one_or_none()
        results.append({
            "business_id": str(bid),
            "name": biz.canonical_name if biz else "—",
            "trade": biz.trade if biz else None,
            "cls": snap.cls if snap else "?",
            "total": float(snap.total) if snap else 0.0,
            "matched": matched,
            "total_signals": len(look_for),
            "ratio": ratio,
        })
    results.sort(key=lambda x: (-x["ratio"], -x["total"]))
    return results[:limit]
