"""Evidence ledger module — append-only, fold-driven.

Dev Spec §6 rules for the ledger:
- Append only. A correction is a new event with `supersedes_id`.
- One event states one signal with one state and its source. No bundled facts.
- `not_detected` (we looked and found nothing) ≠ `observed_no` (source says no) ≠ `unknown`.
- `manually_verified` beats everything except a newer `manually_verified`.
- Two fresh events from different sources that disagree produce `conflicting` → Review.
- An event older than its freshness window folds to `stale` (missing coverage, not value).
"""

from leadbeast.evidence.fold import resolve
from leadbeast.evidence.freshness import DEFAULT_WINDOWS, freshness_for

__all__ = ["DEFAULT_WINDOWS", "freshness_for", "resolve"]
