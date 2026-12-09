"""Unit tests for Panic Alerts matcher + card (Dev Spec §20)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from leadbeast.alerts.card import _REASON_PHRASES, build_card
from leadbeast.alerts.matcher import BusinessState, WatchRule, decide, dedupe_key


def _base_state(**over):
    defaults = dict(
        business_id="biz-1",
        trade="hvac",
        area="Albany, NY",
        priority_class="B",
        pressure_index=72,
        pressure_direction="rising",
        vitality_pass=True,
        can_pay=True,
        top_aspect="leads_leaking",
    )
    defaults.update(over)
    return BusinessState(**defaults)


def test_new_match_on_first_scan():
    d = decide(biz=_base_state(), rule=WatchRule(min_pressure=60))
    assert d.matched
    assert d.event == "new_match"
    assert d.aspect == "leads_leaking"


def test_escalation_on_15_point_jump():
    d = decide(
        biz=_base_state(pressure_index=90),
        rule=WatchRule(min_pressure=60),
        prev_direction="rising",
        prev_index=72,
    )
    assert d.matched
    assert d.event == "escalation"


def test_reopen_after_fading():
    d = decide(
        biz=_base_state(pressure_direction="rising"),
        rule=WatchRule(min_pressure=60),
        prev_direction="fading",
        prev_index=72,
    )
    assert d.matched
    assert d.event == "reopen"


def test_no_match_when_below_threshold():
    d = decide(biz=_base_state(pressure_index=50), rule=WatchRule(min_pressure=60))
    assert not d.matched
    assert d.reason == "below_threshold"


def test_no_match_when_fading_and_rising_only():
    d = decide(
        biz=_base_state(pressure_direction="fading"),
        rule=WatchRule(min_pressure=60, rising_only=True),
    )
    assert not d.matched


def test_vitality_fail_hard_gate():
    d = decide(biz=_base_state(vitality_pass=False), rule=WatchRule())
    assert not d.matched
    assert d.reason == "gate_fail"


def test_can_pay_hard_gate():
    d = decide(biz=_base_state(can_pay=False), rule=WatchRule())
    assert not d.matched


def test_scope_mismatch_industry():
    d = decide(biz=_base_state(trade="dentist"), rule=WatchRule(industries=["hvac"]))
    assert not d.matched
    assert d.reason == "scope"


def test_class_gate():
    d = decide(biz=_base_state(priority_class="C"), rule=WatchRule(min_class="B"))
    assert not d.matched


def test_dedupe_key_stable_inside_bucket():
    k1 = dedupe_key(business_id="biz-1", aspect="leads_leaking", event="new_match", cooldown_bucket=42)
    k2 = dedupe_key(business_id="biz-1", aspect="leads_leaking", event="new_match", cooldown_bucket=42)
    assert k1 == k2


def test_card_uses_neutral_phrase():
    card = build_card(
        business_name="Hartwell Heating and Air",
        trade="hvac",
        area="Albany, NY",
        aspect="leads_leaking",
        pressure=75,
        direction="rising",
        klass="A",
        evidence_count=3,
        confidence="medium",
        detected_at=datetime.now(UTC) - timedelta(minutes=4),
        url="https://leadbeast.local/business/abc",
    )
    assert "Hartwell" in card.title
    assert card.line in _REASON_PHRASES.values()
    # No distress wording leaks through.
    for banned in ("desperate", "failing", "going out of business"):
        assert banned not in card.line.lower()
