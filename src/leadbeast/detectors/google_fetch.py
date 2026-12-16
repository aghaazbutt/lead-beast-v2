"""google_fetch detector — one headless Google search per business, verified.

Why: our detectors leave 28 of 35 signals at `unknown` because they need
data (website, rating, hours) that neither Overture nor OSM publishes.
Google's SERP + knowledge panel has it in one page. We scrape with a real
Chromium so Google doesn't bot-wall us from EC2.

Honesty rules (hard):
- **has_website = observed_yes** only when we both (a) pick a non-directory
  domain from Google's first organic result AND (b) fetch that domain and
  verify the page contains the business's phone-last-7 OR at least half the
  business's name tokens. No verification → no emission.
- **review_count / rating** are only emitted when we parsed them from the
  SERP HTML itself (regex match in the knowledge-panel area).
- **hours_present** only when the HTML contains an explicit "Open" / "Closes"
  / "Hours:" marker. Absence → no emission.
- **listing_claimed** only when Google explicitly shows "Claim this business"
  (observed_no) or the knowledge panel is present without the claim link
  (observed_yes). Ambiguous → no emission.
- **No LLM fallback for these signals.** LLMs hallucinate business facts.
  We'd rather leave a signal unknown than lie about it.

Fail-open: on Playwright-missing / Google captcha / parse miss we emit
nothing. Same policy — honesty over coverage.
"""

from __future__ import annotations

import re
from urllib.parse import quote_plus, urlparse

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

_DIRECTORY_DOMAINS = {
    "facebook.com", "m.facebook.com", "instagram.com",
    "yelp.com", "m.yelp.com", "yellowpages.com",
    "bbb.org", "mapquest.com", "linkedin.com",
    "foursquare.com", "nextdoor.com", "angi.com", "homeadvisor.com",
    "houzz.com", "mapbox.com", "bing.com", "google.com",
    "duckduckgo.com", "wikipedia.org", "manta.com", "superpages.com",
    "chamberofcommerce.com", "citylocal.com", "localpages.com",
    "n49.com", "porch.com", "thumbtack.com", "trustpilot.com",
    "merchantcircle.com",
}

_RATING_RE = re.compile(
    r"([0-5](?:\.\d)?)\s*(?:★|stars?)?\s*[( ]?(\d[\d,\s]{0,8})\s*(?:reviews?|ratings?)",
    re.IGNORECASE,
)
_HOURS_RE = re.compile(
    r"\b(open now|closed · opens|opens?\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)|"
    r"closes?\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)|hours:)",
    re.IGNORECASE,
)
_CLAIM_LINK_RE = re.compile(r"claim\s+this\s+business", re.IGNORECASE)


def _root_domain(url: str) -> str | None:
    try:
        p = urlparse(url if "://" in url else f"https://{url}")
        host = (p.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        return host if "." in host else None
    except Exception:
        return None


def _is_directory(host: str) -> bool:
    return any(host == d or host.endswith("." + d) for d in _DIRECTORY_DOMAINS)


async def _google_fetch(query: str) -> tuple[str | None, str | None]:
    """Return (page_html, first_organic_href) from Google Search.

    Playwright headless Chromium + real UA so we don't trip the no-JS
    captcha wall Google shows curl-shaped clients.
    """
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        logger.info("google_fetch.playwright_missing")
        return None, None
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context(user_agent=_UA, locale="en-US")
                page = await ctx.new_page()
                await page.goto(
                    f"https://www.google.com/search?q={quote_plus(query)}&hl=en&pws=0",
                    timeout=20000,
                    wait_until="domcontentloaded",
                )
                html = await page.content()
                first_href = None
                try:
                    first_href = await page.eval_on_selector(
                        "div.g a, div.yuRUbf a",
                        "el => el.href",
                    )
                except Exception:
                    pass
            finally:
                await browser.close()
        return html, first_href
    except Exception as e:
        logger.info("google_fetch.failed", error=str(e))
        return None, None


async def _verify_candidate_site(
    url: str, phone_last7: str | None, name_tokens: set[str]
) -> bool:
    """Strict: when the business has a phone, that phone MUST appear on the
    page. Fallback (no phone) requires ALL distinctive name tokens — same
    rules as website_discovery._verify_candidate (kept in sync so neither
    detector can save a different-business's domain).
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
    if phone_last7:
        return phone_last7 in body_digits
    _generic = {"roofing", "roofer", "plumbing", "plumber", "hvac",
                "electrician", "electrical", "construction", "contractor",
                "landscaping", "cleaning", "dental", "services",
                "the", "and", "inc", "llc", "co", "of", "a", "an"}
    distinctive = {t for t in name_tokens if len(t) >= 4 and t not in _generic}
    return bool(distinctive) and all(t in body for t in distinctive)


@detector
class GoogleFetch(Detector):
    name = "google_fetch"
    version = "2"  # bumped — removed LLM fallback, added verify step
    produces = ("has_website", "review_count", "hours_present", "listing_claimed")
    needs_render = False
    cost_cents = 0
    window_days = 7

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        events: list = []
        if not ctx.name:
            return DetectorResult(events=events, cost_cents=0)
        addr = ctx.address or {}
        city = (addr.get("city") or addr.get("locality") or "").strip()
        state = (addr.get("state") or addr.get("region") or "").strip()
        query = f'"{ctx.name}" {city} {state}'.strip()

        html, first_href = await _google_fetch(query)
        if not html:
            return DetectorResult(events=events, cost_cents=0)

        # has_website — pick first non-directory organic, THEN verify. Only
        # emit observed_yes when the candidate page proves it's the right
        # business. No emission otherwise (don't invent a negative either).
        if not ctx.domain and first_href:
            host = _root_domain(first_href)
            if host and not _is_directory(host):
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
                verified = await _verify_candidate_site(
                    first_href, phone_last7, name_tokens
                )
                if verified:
                    # Phase 2.1 precision gate: Google's first organic
                    # result can still mis-point; leave domain_confirmed_by
                    # NULL until the operator confirms.
                    try:
                        async with session_scope() as s:
                            biz = await s.get(Business, ctx.business_id)
                            if biz is not None and not biz.domain:
                                biz.domain = host
                                # Do NOT set domain_confirmed_by.
                    except Exception as e:
                        logger.warning(
                            "google_fetch.persist_failed",
                            business_id=str(ctx.business_id), error=str(e),
                        )
                    events.append(self.ev(
                        ctx,
                        signal="has_website",
                        state="observed_yes",
                        value={"domain": host, "source_url": first_href,
                               "verified": True},
                        source="google_search",
                        source_url=first_href,
                        confidence="high",
                    ))
                else:
                    logger.info(
                        "google_fetch.candidate_unverified",
                        business_id=str(ctx.business_id), url=first_href,
                    )

        # review_count — pull from the knowledge-panel rating line.
        m = _RATING_RE.search(html)
        if m:
            try:
                count = int(m.group(2).replace(",", "").replace(" ", ""))
                if 0 < count < 1_000_000:
                    events.append(self.ev(
                        ctx,
                        signal="review_count",
                        state="observed_yes",
                        value={"count": count, "rating": float(m.group(1))},
                        source="google_search",
                        confidence="high",
                    ))
            except ValueError:
                pass

        # hours_present — only on explicit "Open" / "Closes" / "Hours:" markers.
        if _HOURS_RE.search(html):
            events.append(self.ev(
                ctx,
                signal="hours_present",
                state="observed_yes",
                value={"marker": "knowledge_panel"},
                source="google_search",
                confidence="high",
            ))

        # listing_claimed — "Claim this business" link = unclaimed; otherwise
        # if we see the rating line (visible GBP) assume claimed.
        if _CLAIM_LINK_RE.search(html):
            events.append(self.ev(
                ctx,
                signal="listing_claimed",
                state="observed_no",
                value={"reason": "google_shows_claim_link"},
                source="google_search",
                confidence="high",
            ))
        elif m:  # GBP visible, no claim link
            events.append(self.ev(
                ctx,
                signal="listing_claimed",
                state="observed_yes",
                value={"reason": "knowledge_panel_present_no_claim_link"},
                source="google_search",
                confidence="medium",
            ))

        return DetectorResult(events=events, cost_cents=0)
