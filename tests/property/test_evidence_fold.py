"""Property tests for evidence fold (Dev Spec §6 + §16).

Must hold:
- Adding an older event never changes the result.
- Adding a conflicting fresh event always yields `conflicting`.
- `manually_verified` beats everything except newer `manually_verified`.
- Same inputs produce the same output (determinism).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from leadbeast.core.ids import new_id
from leadbeast.domain.enums import EvidenceState
from leadbeast.domain.evidence import EvidenceEvent
from leadbeast.evidence.fold import resolve

BIZ_ID = new_id()
WINDOW = timedelta(days=30)
NOW = datetime(2026, 12, 8, tzinfo=UTC)

# States that are safe to emit without a span (inferred requires one).
_SAFE_STATES: list[EvidenceState] = [
    "observed_yes",
    "observed_no",
    "not_detected",
    "unknown",
    "manually_verified",
]


def _make_event(
    *,
    state: EvidenceState = "observed_yes",
    days_ago: int = 1,
    value_key: str = "a",
    detector_version: str = "1",
    source: str = "test",
    biz_id: UUID | None = None,
    signal: str = "has_website",
) -> EvidenceEvent:
    value = None
    if state in ("observed_yes", "observed_no", "manually_verified"):
        value = {"k": value_key}
    return EvidenceEvent(
        business_id=biz_id or BIZ_ID,
        signal=signal,
        state=state,
        value=value,
        source=source,
        source_url="https://example.com/evidence",
        observed_at=NOW - timedelta(days=days_ago),
        detector="test_detector",
        detector_version=detector_version,
    )


def test_empty_ledger_is_unknown():
    r = resolve([], window=WINDOW, now=NOW)
    assert r.state in ("unknown", "stale")


def test_single_fresh_observed_yes():
    e = _make_event(state="observed_yes", days_ago=1)
    r = resolve([e], window=WINDOW, now=NOW)
    assert r.state == "observed_yes"


def test_superseded_event_is_dropped():
    old = _make_event(state="observed_yes", days_ago=5, value_key="a")
    correction = EvidenceEvent(
        business_id=BIZ_ID,
        signal="has_website",
        state="observed_no",
        value={"k": "b"},
        source="manual",
        observed_at=NOW - timedelta(days=1),
        detector="manual",
        detector_version="1",
        supersedes_id=old.id,
    )
    r = resolve([old, correction], window=WINDOW, now=NOW)
    assert r.state == "observed_no"


def test_manually_verified_beats_fresh_observed():
    fresh = _make_event(state="observed_no", days_ago=1, value_key="b")
    manual = _make_event(
        state="manually_verified", days_ago=2, value_key="a", source="manual"
    )
    r = resolve([fresh, manual], window=WINDOW, now=NOW)
    assert r.state == "manually_verified"


def test_newer_manually_verified_wins_over_older():
    older_manual = _make_event(state="manually_verified", days_ago=5, value_key="x")
    newer_manual = _make_event(state="manually_verified", days_ago=1, value_key="y")
    r = resolve([older_manual, newer_manual], window=WINDOW, now=NOW)
    assert r.state == "manually_verified"
    assert r.value == {"k": "y"}


def test_two_fresh_sources_disagreeing_produce_conflicting():
    a = _make_event(state="observed_yes", days_ago=1, value_key="x", source="src_a")
    b = _make_event(state="observed_no", days_ago=1, value_key="y", source="src_b")
    r = resolve([a, b], window=WINDOW, now=NOW)
    assert r.state == "conflicting"


def test_stale_events_outside_window_fold_to_stale():
    old = _make_event(state="observed_yes", days_ago=90)
    r = resolve([old], window=WINDOW, now=NOW)
    assert r.state == "stale"


@given(days=st.integers(min_value=35, max_value=365))
def test_adding_older_event_never_changes_a_fresh_resolution(days: int):
    """Monotonicity in time — older evidence cannot overturn a fresh resolution."""
    fresh = _make_event(state="observed_yes", days_ago=1, value_key="a")
    base = resolve([fresh], window=WINDOW, now=NOW)
    older = _make_event(state="observed_no", days_ago=days, value_key="b")
    with_older = resolve([fresh, older], window=WINDOW, now=NOW)
    assert base.state == with_older.state


@given(
    state_a=st.sampled_from(_SAFE_STATES),
    state_b=st.sampled_from(_SAFE_STATES),
)
def test_determinism(state_a: EvidenceState, state_b: EvidenceState):
    """Same inputs → same output. Run twice."""
    assume(state_a != "unknown" or state_b != "unknown")
    a = _make_event(state=state_a, days_ago=1, value_key="a", source="src_a")
    b = _make_event(state=state_b, days_ago=2, value_key="a", source="src_b")  # same value
    r1 = resolve([a, b], window=WINDOW, now=NOW)
    r2 = resolve([a, b], window=WINDOW, now=NOW)
    assert r1 == r2


def test_inferred_without_span_rejected_at_model_level():
    """Dev Spec §2 rule 12 — AI-inferred requires a quoted span."""
    with pytest.raises(ValueError, match="span"):
        EvidenceEvent(
            business_id=BIZ_ID,
            signal="services",
            state="inferred",
            value={"services": ["hvac"]},
            source="ai:groq",
            observed_at=NOW,
            detector="cited_extract",
            detector_version="1",
            # no span!
        )
