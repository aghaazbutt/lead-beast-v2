"""Overture row extractors must survive both the legacy string shape AND the
current struct shape ({value, confidence}). The old `str(sites[0])` code
silently corrupted every struct-shaped website → empty payload.website →
business.domain stayed NULL → the "no website I can find" bug.
"""

from __future__ import annotations

from leadbeast.sources.overture import _extract_phone, _extract_website


def test_website_from_string_list():
    row = {"websites": ["https://example.com"]}
    assert _extract_website(row) == "https://example.com"


def test_website_from_struct_list():
    row = {"websites": [{"value": "https://premierroofingservice.com", "confidence": 0.9}]}
    assert _extract_website(row) == "https://premierroofingservice.com"


def test_website_struct_url_alias():
    row = {"websites": [{"url": "example.com"}]}
    assert _extract_website(row) == "example.com"


def test_website_mixed_list_prefers_first_valid():
    row = {"websites": [{"value": ""}, {"value": "second.example.com"}]}
    assert _extract_website(row) == "second.example.com"


def test_website_empty():
    assert _extract_website({"websites": []}) is None
    assert _extract_website({"websites": None}) is None
    assert _extract_website({}) is None


def test_phone_from_string_list():
    assert _extract_phone({"phones": ["+12083515340"]}) == "+12083515340"


def test_phone_from_struct_list():
    assert _extract_phone({"phones": [{"value": "+12083515340"}]}) == "+12083515340"


def test_phone_struct_number_alias():
    assert _extract_phone({"phones": [{"number": "2083515340"}]}) == "2083515340"


def test_phone_strips_whitespace():
    assert _extract_phone({"phones": [{"value": "  +12083515340  "}]}) == "+12083515340"
