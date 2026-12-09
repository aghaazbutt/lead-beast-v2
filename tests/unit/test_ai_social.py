"""Smoke tests for AI adapters + social_links detector."""

from __future__ import annotations

import pytest

from leadbeast.ai.client import GeminiClient, GroqClient, OllamaClient, get_model_client
from leadbeast.core.ids import new_id
from leadbeast.detectors.base import DetectorContext
from leadbeast.detectors.social_links import SocialLinks


def test_model_client_factory_groq():
    c = get_model_client("groq")
    assert isinstance(c, GroqClient)
    assert c.name == "groq"


def test_model_client_factory_gemini():
    c = get_model_client("gemini")
    assert isinstance(c, GeminiClient)
    assert c.name == "gemini"


def test_model_client_factory_ollama():
    c = get_model_client("ollama")
    assert isinstance(c, OllamaClient)
    assert c.name == "ollama"


def test_model_client_factory_rejects_unknown():
    with pytest.raises(ValueError):
        get_model_client("unknown")


@pytest.mark.asyncio
async def test_social_links_finds_facebook_instagram():
    """Pure HTML parsing — no network."""
    html = """
    <html><body>
      Follow us: <a href="https://www.facebook.com/hartwellhvac">FB</a>
                 <a href="https://instagram.com/hartwellhvac">IG</a>
                 <a href="https://www.linkedin.com/company/hartwell-hvac">LI</a>
    </body></html>
    """
    import respx
    import httpx as httpx_mod
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://example.com").mock(return_value=httpx_mod.Response(200, text=html))
        ctx = DetectorContext(
            business_id=new_id(), name="Hartwell", domain="example.com",
            website="https://example.com",
        )
        r = await SocialLinks().run(ctx)
    fb = next(e for e in r.events if e.signal == "fb_present")
    ig = next(e for e in r.events if e.signal == "ig_present")
    li = next(e for e in r.events if e.signal == "li_present")
    presence = next(e for e in r.events if e.signal == "social_presence")
    assert fb.state == "observed_yes"
    assert ig.state == "observed_yes"
    assert li.state == "observed_yes"
    assert presence.state == "observed_yes"


@pytest.mark.asyncio
async def test_social_links_absent_is_observed_no():
    html = "<html><body>Hello world, no socials here.</body></html>"
    import respx
    import httpx as httpx_mod
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://example.com").mock(return_value=httpx_mod.Response(200, text=html))
        ctx = DetectorContext(
            business_id=new_id(), name="X", domain="example.com",
            website="https://example.com",
        )
        r = await SocialLinks().run(ctx)
    presence = next(e for e in r.events if e.signal == "social_presence")
    assert presence.state == "observed_no"
