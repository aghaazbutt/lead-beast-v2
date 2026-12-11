"""Fold a sequence of EvidenceEvents into one Resolved value per Dev Spec §6.

Pure function — no I/O, no clock reads (window comes in explicitly). Tests pass
`now` to prove determinism.

Rules in order:
1. Drop any event referenced by `supersedes_id` on a later event (corrections).
2. If any `manually_verified` event survives, the latest one wins.
3. From the remaining events in the freshness window ("fresh"):
   a. Take the "decisive" ones (`observed_yes` / `observed_no`).
   b. If decisive events disagree on `value`, return `conflicting`.
   c. Otherwise pick the highest-ranked state, breaking ties by `observed_at`.
4. If no fresh events but some live events exist, return `stale` based on latest.
5. If nothing survives, return `unknown`.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID

from leadbeast.domain.evidence import EvidenceEvent, Resolved

# Dev Spec §6 — rank() orders states: observed_* above inferred above not_detected above unknown.
_STATE_RANK: dict[str, int] = {
    "observed_yes": 5,
    "observed_no": 5,
    "manually_verified": 6,  # beats everything except a newer manually_verified
    "inferred": 4,
    "not_detected": 3,
    "stale": 2,
    "conflicting": 1,
    "unknown": 0,
}


def _superseded_ids(events: list[EvidenceEvent]) -> set[UUID]:
    """IDs that a later event has `supersedes_id`-chained."""
    return {e.supersedes_id for e in events if e.supersedes_id is not None}


def _value_key(e: EvidenceEvent) -> str:
    """Comparable representation of an event's value for conflict detection."""
    if e.value is None:
        return "__none__" + e.state
    # Sort keys for deterministic string form
    return "|".join(f"{k}={e.value[k]}" for k in sorted(e.value))


def resolve(
    events: list[EvidenceEvent],
    *,
    window: timedelta,
    now: datetime,
) -> Resolved:
    """Fold events for one (business_id, signal) pair."""
    if not events:
        # Dev Spec §6 — empty ledger yields unknown, never silently None.
        return Resolved.stale(latest=None)

    superseded = _superseded_ids(events)
    live = [e for e in events if e.id not in superseded]
    if not live:
        return Resolved.stale(latest=None)

    # Step 2: manually_verified beats everything else except a newer manually_verified.
    manual = [e for e in live if e.state == "manually_verified"]
    if manual:
        latest_manual = max(manual, key=lambda e: e.observed_at)
        return Resolved.from_event(latest_manual)

    # Step 3: fresh window
    fresh = [e for e in live if (now - e.observed_at) <= window]
    if not fresh:
        latest_live = max(live, key=lambda e: e.observed_at)
        return Resolved.stale(latest=latest_live)

    # Decisive events (observed_*). An inferred fact needs a quoted span (enforced
    # at EvidenceEvent construction) but is not "decisive" for conflict detection.
    decisive = [e for e in fresh if e.state in ("observed_yes", "observed_no")]

    # Per-(detector, version, source) dedupe: an earlier run of the SAME
    # (detector + source) is superseded by its latest run. Two *different*
    # sources that disagree still produce a real conflict.
    # Fixes: re-processing a business after Places-Details enrichment used to
    # leave stacked has_website=observed_no (pre-enrichment) and observed_yes
    # (post-enrichment) rows, both from detector=website_presence + source=http,
    # which the fold marked conflicting → review for every reprocessed lead.
    if decisive:
        by_source: dict[tuple[str, str, str], EvidenceEvent] = {}
        for e in decisive:
            key = (e.detector, e.detector_version, e.source)
            prev = by_source.get(key)
            if prev is None or e.observed_at > prev.observed_at:
                by_source[key] = e
        decisive = list(by_source.values())

    # Conflict detection: a SIGNAL conflicts only when its decisive STATE
    # disagrees (yes vs no). Numeric value variance within the same state
    # (e.g. load_time elapsed_ms=234 vs 189 across runs) is not a conflict —
    # that's normal measurement drift. Previously used _value_key which
    # treated every value-dict change as a conflict and flipped the lead
    # class to "review" on every reprocess.
    if len({e.state for e in decisive}) > 1:
        return Resolved.conflicting(decisive)

    # Otherwise pick the highest-ranked state, latest first for tie-break.
    pool = decisive if decisive else fresh
    winner = max(pool, key=lambda e: (_STATE_RANK[e.state], e.observed_at))
    return Resolved.from_event(winner)
