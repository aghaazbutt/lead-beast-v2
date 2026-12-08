"""Unit tests for the Visibility Audit assembler + HTML renderer."""

from __future__ import annotations

from datetime import UTC, datetime

from leadbeast.audit.assembler import build_audit
from leadbeast.audit.report import render_audit_html
from leadbeast.core.ids import new_id
from leadbeast.domain.evidence import Resolved
from leadbeast.scoring.facts import Facts

NOW = datetime(2026, 12, 8, tzinfo=UTC)


def _r(biz_id, signal, state):
    return Resolved(
        business_id=biz_id, signal=signal, state=state, source="test",
        observed_at=NOW, detector="test", detector_version="1", confidence="high",
    )


def test_audit_builds_fix_plan_from_gaps():
    biz_id = new_id()
    facts = Facts(
        business_id=biz_id,
        resolved={
            "has_website": _r(biz_id, "has_website", "observed_no"),
            "listing_claimed": _r(biz_id, "listing_claimed", "observed_no"),
            "review_velocity": _r(biz_id, "review_velocity", "not_detected"),
        },
    )
    audit = build_audit(
        business_id=biz_id,
        business_name="Hartwell Heating and Air",
        facts=facts,
        monthly_fee=149.0,
        customer_value_low=357.0,
        customer_value_high=745.0,
    )
    titles = [step["title"] for step in audit.fix_plan]
    assert any("map listing" in t.lower() for t in titles)
    assert any("website" in t.lower() for t in titles)
    assert len(audit.fix_plan) == 3


def test_audit_payback_range():
    biz_id = new_id()
    facts = Facts(business_id=biz_id, resolved={})
    audit = build_audit(
        business_id=biz_id,
        business_name="X",
        facts=facts,
        monthly_fee=100.0,
        customer_value_low=240.0,
        customer_value_high=500.0,
    )
    assert audit.payback_range == (2.4, 5.0)


def test_audit_renders_html():
    biz_id = new_id()
    facts = Facts(
        business_id=biz_id,
        resolved={
            "has_website": _r(biz_id, "has_website", "observed_no"),
            "listing_claimed": _r(biz_id, "listing_claimed", "observed_no"),
        },
    )
    audit = build_audit(business_id=biz_id, business_name="Test Co", facts=facts)
    html = render_audit_html(audit)
    assert "Test Co" in html
    assert "A simple fix plan" in html
    assert "Evidence" in html
    assert "What we checked" in html
