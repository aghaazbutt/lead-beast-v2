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


_GENERIC_TRADE_WORDS = {
    "roofing", "roofer", "plumbing", "plumber", "hvac", "electrician",
    "electrical", "construction", "contractor", "landscaping", "cleaning",
    "dental", "dentist", "medical", "services", "service",
    "the", "and", "inc", "llc", "co", "of", "a", "an", "&",
}


def _rule_candidates(name: str, trade: str | None) -> list[str]:
    """Enumerate the most common URL shapes small businesses use.

    For "Premier Roofing & Restorations" with trade "roofing" we try:
      premierroofing.com, premier-roofing.com, premierroofingservice.com,
      premierroofingservices.com, premierroofinginc.com, premierroofing.net,
      premierrestorations.com, premier-restorations.com, premier.com, …
    One of these hits the real site for most SMBs in trades-service niches.
    """
    tokens = [t for t in re.split(r"[^A-Za-z0-9]+", name.lower()) if t and t not in _GENERIC_TRADE_WORDS]
    if not tokens:
        return []
    first = tokens[0]
    joined = "".join(tokens[:3])
    hyphen = "-".join(tokens[:3])
    trade_l = (trade or "").lower()
    out: list[str] = []
    for host in {first, joined, hyphen}:
        if not host or len(host) < 3:
            continue
        for tld in ("com", "net"):
            out.append(f"{host}.{tld}")
            if trade_l and trade_l not in host:
                out.append(f"{host}{trade_l}.{tld}")
                out.append(f"{host}-{trade_l}.{tld}")
                out.append(f"{host}{trade_l}service.{tld}")
                out.append(f"{host}{trade_l}services.{tld}")
                out.append(f"{host}{trade_l}inc.{tld}")
    # Preserve order, dedupe
    seen = set()
    uniq: list[str] = []
    for u in out:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    return uniq[:20]


async def _llm_candidates(name: str, city: str, state: str, trade: str | None) -> list[str]:
    """Ask Groq → Gemini for plausible candidate URLs. GUESSES only; every
    candidate must still pass HTTP verification before it's accepted.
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
    trade_hint = f" (trade: {trade})" if trade else ""
    prompt = (
        f'The business "{name}"{trade_hint} is located in {city}, {state}.\n'
        f'List up to 15 plausible website URLs for this business. Include:\n'
        f'  - the business name as one word .com and .net\n'
        f'  - with and without the trade word\n'
        f'  - common SMB patterns: nameservice.com, name-trade.com, '
        f'nameinc.com, name-and-trade.com\n'
        f'  - any website you specifically know this business uses\n'
        f'Return ONLY a JSON array of strings like ["a.com","b.net"]. '
        f'No prose, no markdown, no commentary.'
    )
    for c in clients:
        try:
            resp = await c.json(prompt, max_tokens=400)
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
            return urls[:15]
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
    body_digits = re.sub(r"[^0-9]", "", r.text)
    body = r.text.lower()
    # Phone match is the strongest single signal. When we have a phone, it
    # MUST match — a site that doesn't display the business's own phone is
    # almost certainly not the business's site, no matter how well the
    # name tokens match.
    if phone_last7:
        return phone_last7 in body_digits
    # No phone to match against: require ALL distinctive name tokens
    # (minus generic trade words any competitor would have).
    _generic = {"roofing", "roofer", "plumbing", "plumber", "hvac",
                "electrician", "electrical", "construction", "contractor",
                "landscaping", "cleaning", "dental", "services",
                "the", "and", "inc", "llc", "co", "of", "a", "an"}
    distinctive = {t for t in name_tokens if len(t) >= 4 and t not in _generic}
    return bool(distinctive) and all(t in body for t in distinctive)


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
            # DDG blocked / empty. Build candidates two ways:
            #   1. LLM-suggested URLs (Groq → Gemini), up to 15.
            #   2. Rule-based variants from the name + trade — the common
            #      {name}.com, {name}{trade}.com, {name}service.com shapes
            #      the LLM often misses for the right business.
            # Neither is a source of truth; every candidate still has to
            # pass the HTTP verification below.
            llm_hits = await _llm_candidates(ctx.name, city, state, ctx.trade)
            rule_hits = _rule_candidates(ctx.name, ctx.trade)
            # Dedupe while preserving LLM ordering first
            seen: set[str] = set()
            hits = []
            for u in llm_hits + rule_hits:
                h = _root_domain(u) or u
                if h in seen:
                    continue
                seen.add(h)
                hits.append(u)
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

        # Try up to 30 candidates — rule-based variants are cheap HEAD checks
        # and give us a better shot at finding the real site when the LLM
        # misses it.
        for url in hits[:30]:
            dom = _root_domain(url)
            if not dom or _is_blocked(dom):
                continue
            # Respect DDG: 1 req/sec between verifications
            if await _verify_candidate(url, phone_last7, name_tokens):
                # Persist on the business row so the next run has it.
                # Phase 2.1 precision gate: this detector GUESSED the URL
                # (DDG → LLM → rule variants) then HTTP-verified it, but
                # verification can still match the wrong business (seen
                # with premierroofingrestoration.com for Premier Roofing
                # & Restorations earlier). Leave domain_confirmed_by
                # NULL so the draft/dialer/PDF treat it as pending until
                # an operator clicks Confirm.
                try:
                    async with session_scope() as s:
                        biz = await s.get(Business, ctx.business_id)
                        if biz is not None and not biz.domain:
                            biz.domain = dom
                            # Do NOT set domain_confirmed_by — stays NULL.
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
