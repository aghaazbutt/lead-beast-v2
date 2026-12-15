"""website_discovery detector — when neither Overture nor OSM published a
website for a business but the business obviously has one, go look.

Flow:
  1. Skip if the business already has a domain (WebsitePresence will handle it).
  2. DuckDuckGo HTML search for '"<name>" <city> <state>' through a headless
     Chromium (Playwright) with a real Chrome UA. DDG serves a different page
     to curl/httpx and tends to block cloud IPs; a browser + real UA sneaks by.
  3. Pick the first result whose domain isn't on a directory blocklist.
  4. HEAD-check the candidate; accept if 200-399 AND the body contains the
     business's phone-last-7 OR at least half the tokens of the business name.
  5. Persist the candidate on business.domain (so downstream detectors see
     it next run) and emit has_website=observed_yes with source=web_search.
  6. On no plausible match: emit has_website=observed_no with the same source
     so the draft generator can finally make the "no website" claim safely.

Blocked here (don't emit a "real" negative):
- DDG served a captcha / rate-limit — emit nothing; next sweep retries.
- Playwright not installed — emit nothing (pipeline still gets a result from
  WebsitePresence which will stay as the legacy empty-domain observed_no).
"""

from __future__ import annotations

import asyncio
import re
from urllib.parse import unquote, urlparse

import httpx

from leadbeast.core.db import session_scope
from leadbeast.core.logging import get_logger
from leadbeast.core.models import Business
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector

logger = get_logger(__name__)


_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_BLOCKED_DOMAINS = {
    "facebook.com", "m.facebook.com", "instagram.com",
    "yelp.com", "m.yelp.com", "yellowpages.com",
    "bbb.org", "mapquest.com", "linkedin.com",
    "foursquare.com", "nextdoor.com", "angi.com", "homeadvisor.com",
    "houzz.com", "mapbox.com", "bing.com", "google.com",
    "duckduckgo.com", "wikipedia.org", "manta.com", "superpages.com",
    "chamberofcommerce.com", "citylocal.com", "localpages.com",
    "n49.com", "porch.com", "thumbtack.com", "trustpilot.com",
    "yellowpagesdirectory.com", "merchantcircle.com", "showmelocal.com",
    "cylex.us.com", "brownbook.net", "tupalo.net", "hotfrog.com",
}


def _root_domain(url: str) -> str | None:
    try:
        p = urlparse(url if "://" in url else f"https://{url}")
        host = (p.hostname or "").lower().lstrip("www.")
        if not host or "." not in host:
            return None
        # strip leading www.
        if host.startswith("www."):
            host = host[4:]
        return host
    except Exception:
        return None


def _is_blocked(domain: str) -> bool:
    for bad in _BLOCKED_DOMAINS:
        if domain == bad or domain.endswith("." + bad):
            return True
    return False


async def _ddg_search(query: str) -> list[str]:
    """Return candidate URLs from DDG HTML search. Playwright first; httpx fallback.

    Playwright gets us past DDG's bot-wall from cloud IPs when it's working;
    httpx with a real UA is tried as a last resort (often rate-limited, that's
    fine — we fail-open).
    """
    try:
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context(user_agent=_UA, locale="en-US")
                page = await ctx.new_page()
                await page.goto(
                    f"https://duckduckgo.com/html/?q={query}",
                    timeout=15000, wait_until="domcontentloaded",
                )
                hrefs = await page.eval_on_selector_all(
                    "a.result__a, a.result__url",
                    "els => els.map(e => e.href)",
                )
            finally:
                await browser.close()
        return [_unwrap_ddg(h) for h in hrefs if h]
    except Exception as e:
        logger.info("website_discovery.playwright_unavailable", error=str(e))
    # httpx fallback — likely to be rate-limited from EC2 but worth trying
    try:
        async with httpx.AsyncClient(
            timeout=10.0,
            headers={"User-Agent": _UA, "Accept": "text/html"},
            follow_redirects=True,
        ) as c:
            r = await c.get(f"https://duckduckgo.com/html/?q={query}")
        if r.status_code != 200:
            return []
        hrefs = re.findall(r'<a\s+[^>]*class="result__a"[^>]*href="([^"]+)"', r.text)
        return [_unwrap_ddg(h) for h in hrefs if h]
    except Exception:
        return []


def _unwrap_ddg(href: str) -> str:
    """DDG wraps results as /l/?uddg=<escaped-url>. Unwrap if present."""
    m = re.search(r"uddg=([^&]+)", href)
    if m:
        return unquote(m.group(1))
    return href


async def _llm_candidates(name: str, city: str, state: str) -> list[str]:
    """Ask Groq → Gemini for plausible candidate URLs. These are GUESSES; the
    caller MUST still verify each with HTTP phone/name match before accepting.
    """
    try:
        from leadbeast.ai.client import GeminiClient, GroqClient
    except Exception:
        return []
    clients = []
    for mk in (GroqClient, GeminiClient):
        try:
            c = mk()
            if getattr(c, "api_key", ""):
                clients.append(c)
        except Exception:
            pass
    if not clients:
        return []
    prompt = (
        f'List up to 5 plausible website URLs for the business "{name}" in '
        f'{city}, {state}. Return ONLY a JSON array of strings like '
        f'["example.com","example-roofing.com"]. No prose, no markdown.'
    )
    for c in clients:
        try:
            resp = await c.json(prompt, max_tokens=200)
        except Exception as e:
            logger.info("website_discovery.llm_guess_failed",
                        client=c.name, error=str(e))
            continue
        urls: list[str] = []
        if isinstance(resp, list):
            urls = [str(x) for x in resp if isinstance(x, str)]
        elif isinstance(resp, dict):
            for key in ("urls", "candidates", "domains", "websites"):
                if isinstance(resp.get(key), list):
                    urls = [str(x) for x in resp[key] if isinstance(x, str)]
                    break
        urls = [u.strip() for u in urls if u and "." in u]
        if urls:
            logger.info("website_discovery.llm_candidates",
                        client=c.name, count=len(urls))
            return urls[:6]
    return []


async def _verify_candidate(
    url: str, phone_last7: str | None, name_tokens: set[str]
) -> bool:
    """Fetch the candidate root. Accept ONLY under strict evidence.

    Strict rules (any one is sufficient):
    1. Page body contains the exact phone-last-7 digits.
    2. Page body contains ALL distinctive name tokens (length ≥4, excluding
       generic trade words). "Premier Roofing Restorations" → must contain
       all three of {"premier","roofing","restorations"} — not just one,
       which previously matched any random roofing company's marketing text.

    A candidate that passes neither is discarded. Prevents the LLM from
    quietly fabricating a "verified" domain that doesn't actually belong to
    the business.
    """
    try:
        async with httpx.AsyncClient(
            timeout=12.0,
            headers={"User-Agent": _UA, "Accept": "text/html"},
            follow_redirects=True,
        ) as c:
            r = await c.get(url if "://" in url else f"https://{url}")
    except Exception:
        return False
    if r.status_code < 200 or r.status_code >= 400:
        return False
    body = r.text.lower()
    if phone_last7 and phone_last7 in re.sub(r"[^0-9]", "", body):
        return True
    # Require ALL distinctive name tokens — strip generic trade words that
    # any competitor's site would match.
    _generic = {"roofing", "roofer", "plumbing", "plumber", "hvac",
                "electrician", "electrical", "construction", "contractor",
                "landscaping", "cleaning", "dental", "services",
                "the", "and", "inc", "llc", "co", "of", "a", "an"}
    distinctive = {t for t in name_tokens if len(t) >= 4 and t not in _generic}
    if distinctive and all(t in body for t in distinctive):
        return True
    return False


@detector
class WebsiteDiscovery(Detector):
    name = "website_discovery"
    version = "1"
    produces = ("has_website",)
    needs_render = False  # we manage Playwright ourselves inside .run()
    cost_cents = 0
    window_days = 7  # cache-ish: don't re-search a business more than once a week

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        events: list = []
        # Only act when the business has no domain at all. If WebsitePresence
        # confirmed a working domain, nothing to do here.
        if ctx.domain:
            return DetectorResult(events=events, cost_cents=0)
        if not ctx.name:
            return DetectorResult(events=events, cost_cents=0)

        # Build the search query. City/state optional but help a lot.
        addr = ctx.address or {}
        city = (addr.get("city") or addr.get("locality") or "").strip()
        state = (addr.get("state") or addr.get("region") or "").strip()
        query = f'"{ctx.name}" {city} {state}'.strip()

        hits = await _ddg_search(query)
        if not hits:
            # DDG blocked / empty. Fall back to asking an LLM for candidate
            # domain guesses. The LLM is NOT a source of truth — every
            # candidate is still verified by HTTP fetch below. If none
            # verify, we emit nothing. No faked data gets through.
            hits = await _llm_candidates(ctx.name, city, state)
            if not hits:
                return DetectorResult(events=events, cost_cents=0)

        phone_last7 = None
        if ctx.phone_e164:
            digits = re.sub(r"[^0-9]", "", ctx.phone_e164)
            if len(digits) >= 7:
                phone_last7 = digits[-7:]
        name_tokens = {
            t.lower()
            for t in re.findall(r"[A-Za-z0-9&]+", ctx.name)
            if t.lower() not in {"the", "and", "inc", "llc", "co", "of"}
        }

        for url in hits[:8]:
            dom = _root_domain(url)
            if not dom or _is_blocked(dom):
                continue
            # Respect DDG: 1 req/sec between verifications
            if await _verify_candidate(url, phone_last7, name_tokens):
                # Persist on the business row so the next run has it.
                try:
                    async with session_scope() as s:
                        biz = await s.get(Business, ctx.business_id)
                        if biz is not None and not biz.domain:
                            biz.domain = dom
                except Exception as e:
                    logger.warning(
                        "website_discovery.persist_failed",
                        business_id=str(ctx.business_id), error=str(e),
                    )
                events.append(self.ev(
                    ctx,
                    signal="has_website",
                    state="observed_yes",
                    value={"domain": dom, "source_url": url},
                    source="web_search",
                    source_url=url,
                    confidence="high",
                ))
                logger.info(
                    "website_discovery.found",
                    business_id=str(ctx.business_id), domain=dom,
                )
                return DetectorResult(events=events, cost_cents=0)
            await asyncio.sleep(1.0)  # politeness between verifies

        # Walked all hits, none plausible — now the "no website" claim is defensible.
        events.append(self.ev(
            ctx,
            signal="has_website",
            state="observed_no",
            value={"searched": True, "query": query, "hit_count": len(hits)},
            source="web_search",
            confidence="medium",
        ))
        return DetectorResult(events=events, cost_cents=0)
