"""Smoke tests for Phase 3 modules: contacts, drafts, policy, cost guard."""

from __future__ import annotations

import pytest

from leadbeast.core.ids import new_id
from leadbeast.domain.business import Business
from leadbeast.domain.evidence import Resolved
from leadbeast.domain.score import ScoreResult
from leadbeast.outreach.drafts import draft_opener, lint_draft
from leadbeast.policy.engine import PolicyContext, check


def test_policy_blocks_banned_wording():
    d = check(PolicyContext(action="draft", draft_body="Hi, your business is failing fast."))
    assert d.verdict == "needs_review"
    assert any(r.startswith("banned_word") for r in d.reasons)


def test_policy_blocks_low_precision_cited_signals():
    d = check(PolicyContext(
        action="draft",
        draft_body="Hi, nice business.",
        cited_signal_precision={"review_pace": 0.8},
    ))
    assert d.verdict == "needs_review"


def test_policy_allows_clean_draft():
    d = check(PolicyContext(
        action="draft",
        draft_body="Hi, I noticed your map listing could use an update.",
        cited_signal_precision={"listing_claimed": 0.97},
        cited_signal_states={"listing_claimed": "observed_no"},
    ))
    assert d.verdict == "allow"


def test_policy_blocks_suppressed_lead():
    d = check(PolicyContext(
        action="draft",
        draft_body="Hi",
        suppression_matches=["email_match"],
    ))
    assert d.verdict == "deny"


def test_draft_opener_builds_body_from_evidence():
    biz = Business(
        id=new_id(),
        canonical_name="Hartwell Heating and Air",
        domain="hartwellheating.com",
        trade="hvac",
    )
    biz_id = biz.id
    resolved = {
        "has_website": Resolved(
            business_id=biz_id, signal="has_website", state="observed_no",
            source="http", observed_at=biz.model_dump()["id"].__class__ and __import__("datetime").datetime(2026, 12, 8, tzinfo=__import__("datetime").timezone.utc),
            detector="test", detector_version="1", confidence="high",
        ) if False else Resolved(
            business_id=biz_id, signal="has_website", state="observed_no",
            source="http", observed_at=__import__("datetime").datetime(2026, 12, 8, tzinfo=__import__("datetime").timezone.utc),
            detector="test", detector_version="1", confidence="high",
        ),
    }
    score = ScoreResult(
        business_id=biz_id, campaign_id=new_id(), pack_version="1",
        need=35, ability=15, timing=5, reach=10,
        coverage={"need": 0.7, "ability": 0.3, "timing": 0.1, "reach": 0.5},
        confidence="medium", total=65, cls="B", gates=[],
    )
    result = draft_opener(
        business=biz, resolved=resolved, score=score, contact=None,
        operator_name="Jane", campaign_id=score.campaign_id,
    )
    assert result.draft is not None
    assert "Hartwell Heating and Air" in result.draft.body
    assert "website" in result.draft.body.lower()
    assert result.decision.verdict == "allow"


def test_lint_rejects_distress_wording():
    d = lint_draft(
        "Your business is desperate for help.",
        cited_precisions={},
        cited_states={},
    )
    assert d.verdict == "needs_review"
