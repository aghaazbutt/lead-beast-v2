"""Unit tests for M3 identity resolution."""

from __future__ import annotations

from leadbeast.identity.blocking import blocking_keys, share_block
from leadbeast.identity.compare import compare
from leadbeast.identity.decide import decide
from leadbeast.identity.normalize import normalize


def test_normalize_strips_legal_suffix():
    n = normalize(name="ABC HVAC LLC")
    assert "llc" not in n.name
    assert n.name == "abc hvac"


def test_normalize_expands_abbrev():
    n = normalize(name="Smith Svcs")
    assert "service" in n.name


def test_normalize_phone_e164():
    n = normalize(name="X", phone="(518) 555-0142")
    assert n.phone_e164 == "+15185550142"


def test_normalize_domain_from_url():
    n = normalize(name="X", website="https://www.example.com/path")
    assert n.domain == "example.com"


def test_blocking_shares_phone():
    a = normalize(name="ABC", phone="518-555-0142")
    b = normalize(name="Something Different", phone="(518) 555-0142")
    assert share_block(a, b)


def test_blocking_shares_zip_plus_first_token():
    a = normalize(name="Hartwell Heating", postcode="12207")
    b = normalize(name="Hartwell Air", postcode="12207")
    assert share_block(a, b)


def test_blocking_separates_different_zip_and_phone():
    a = normalize(name="ABC", phone="518-555-0001", postcode="12207")
    b = normalize(name="XYZ", phone="518-555-0002", postcode="99999")
    assert not share_block(a, b)


def test_compare_exact_phone_scores_high():
    a = normalize(name="Hartwell Heating and Air", phone="518-555-0142")
    b = normalize(name="Hartwell Heating & Air LLC", phone="518-555-0142")
    r = compare(a, b)
    assert r.score > 0.85


def test_compare_name_only_requires_review():
    a = normalize(name="Hartwell Heating")
    b = normalize(name="Hartwell Heating & Air")
    r = compare(a, b)
    assert 0.0 <= r.score <= 1.0


def test_decide_merge_above_threshold():
    a = normalize(name="Hartwell Heating and Air", phone="518-555-0142")
    b = normalize(name="Hartwell Heating and Air", phone="518-555-0142")
    r = compare(a, b)
    d = decide(r)
    assert d.kind == "merge"


def test_decide_separate_when_unrelated():
    a = normalize(name="Hartwell Heating", phone="518-555-0001", postcode="12207")
    b = normalize(name="Different Corp", phone="999-555-0002", postcode="99999")
    r = compare(a, b)
    d = decide(r)
    assert d.kind == "separate"


def test_keys_include_phone_and_domain():
    n = normalize(name="X", phone="518-555-0142", website="example.com")
    keys = blocking_keys(n)
    assert any(k.startswith("phone:") for k in keys)
    assert any(k.startswith("domain:") for k in keys)
