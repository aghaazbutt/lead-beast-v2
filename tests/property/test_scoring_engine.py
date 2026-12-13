"""Property tests for scoring engine per Dev Spec §10.

Mandatory invariants:
- Adding an irrelevant / unknown signal never raises the score.
- Lowering coverage never raises the score.
- A failed gate never produces class A.
- An open conflict always produces class 'review'.
- Same inputs, same output.
"""

from __future__ import annotations

from datetime import UTC, datetime

from hypothesis import given
from hypothesis import strategies as st

from leadbeast.core.ids import new_id
from leadbeast.domain.evidence import Resolved
from leadbeast.packs.schema import GateConfig, PackSpec, PartWeights, SignalWeight
from leadbeast.scoring.engine import score
from leadbeast.scoring.facts import Facts

NOW = datetime(2026, 12, 8, tzinfo=UTC)


def _make_pack() -> PackSpec:
    return PackSpec(
        id="t",
        name="Test",
        version="1",
        weights=PartWeights(need=40, ability=30, timing=10, reach=20),
        gates=GateConfig(vitality_min_signals=1, service_fit_min=60.0, winnability_min=40.0),
        need=[
            SignalWeight(
                signal="has_website",
                weight=2.0,
                polarity="contradicts",
                value_map={"observed_yes": 0.0, "observed_no": 1.0, "unknown": 0.0},
            ),
        ],
        ability=[
            SignalWeight(
                signal="review_velocity",
                weight=1.0,
                polarity="supports",
                value_map={"observed_yes": 1.0, "observed_no": 0.0, "unknown": 0.0},
            ),
        ],
        timing=[],
        reach=[
            SignalWeight(
                signal="contact_path",
                weight=1.0,
                polarity="supports",
                value_map={"observed_yes": 1.0, "observed_no": 0.0, "unknown": 0.0},
            ),
        ],
    )


def _resolved(biz_id, signal: str, state: str) -> Resolved:
    return Resolved(
        business_id=biz_id,
        signal=signal,
        state=state,  # type: ignore[arg-type]
        source="test",
        observed_at=NOW,
        detector="test",
        detector_version="1",
        confidence="high",
    )


def _base_facts(biz_id) -> Facts:
    return Facts(
        business_id=biz_id,
        resolved={
            "has_website": _resolved(biz_id, "has_website", "observed_no"),
            "review_velocity": _resolved(biz_id, "review_velocity", "observed_yes"),
            "contact_path": _resolved(biz_id, "contact_path", "observed_yes"),
        },
        vitality_signals_present=2,
        service_fit=80,
        winnability=70,
        has_usable_contact=True,
    )


def test_baseline_scores_and_classes():
    biz_id = new_id()
    pack = _make_pack()
    facts = _base_facts(biz_id)
    r = score(facts, pack)
    assert r.total > 0
    assert r.cls in ("A", "B")


def test_failed_vitality_yields_class_D():
    biz_id = new_id()
    pack = _make_pack()
    facts = _base_facts(biz_id).__class__(
        business_id=biz_id,
        resolved=_base_facts(biz_id).resolved,
        vitality_signals_present=0,
        service_fit=80,
        winnability=70,
        has_usable_contact=True,
    )
    r = score(facts, pack)
    assert r.cls == "D"


def test_open_conflict_yields_R():
    """lb-score-1.1 §8.2.9 — conflicting evidence → class R (no score)."""
    biz_id = new_id()
    pack = _make_pack()
    base = _base_facts(biz_id)
    conflict_resolved = dict(base.resolved)
    conflict_resolved["has_website"] = _resolved(biz_id, "has_website", "conflicting")
    facts = Facts(
        business_id=biz_id,
        resolved=conflict_resolved,
        vitality_signals_present=2,
        service_fit=80,
        winnability=70,
        has_usable_contact=True,
    )
    r = score(facts, pack)
    assert r.cls == "R"


def test_adding_unknown_signal_never_raises_score():
    biz_id = new_id()
    pack = _make_pack()
    base = _base_facts(biz_id)
    r_base = score(base, pack)

    extended_resolved = dict(base.resolved)
    extended_resolved["random_unknown_signal"] = _resolved(
        biz_id, "random_unknown_signal", "unknown"
    )
    facts2 = Facts(
        business_id=biz_id,
        resolved=extended_resolved,
        vitality_signals_present=base.vitality_signals_present,
        service_fit=base.service_fit,
        winnability=base.winnability,
        has_usable_contact=base.has_usable_contact,
    )
    r2 = score(facts2, pack)
    assert r2.total <= r_base.total + 0.01


def test_determinism():
    biz_id = new_id()
    pack = _make_pack()
    facts = _base_facts(biz_id)
    r1 = score(facts, pack)
    r2 = score(facts, pack)
    assert r1.total == r2.total
    assert r1.cls == r2.cls


@given(service_fit=st.floats(min_value=0, max_value=59, allow_nan=False))
def test_low_service_fit_never_produces_A(service_fit: float):
    biz_id = new_id()
    pack = _make_pack()
    base = _base_facts(biz_id)
    facts = Facts(
        business_id=biz_id,
        resolved=base.resolved,
        vitality_signals_present=base.vitality_signals_present,
        service_fit=service_fit,
        winnability=base.winnability,
        has_usable_contact=base.has_usable_contact,
    )
    r = score(facts, pack)
    assert r.cls != "A"


@given(winnability=st.floats(min_value=0, max_value=39, allow_nan=False))
def test_low_winnability_never_produces_A(winnability: float):
    biz_id = new_id()
    pack = _make_pack()
    base = _base_facts(biz_id)
    facts = Facts(
        business_id=biz_id,
        resolved=base.resolved,
        vitality_signals_present=base.vitality_signals_present,
        service_fit=base.service_fit,
        winnability=winnability,
        has_usable_contact=base.has_usable_contact,
    )
    r = score(facts, pack)
    assert r.cls != "A"
