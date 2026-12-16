"""yelp_bbb_discovery — find a business's website by scraping its Yelp or BBB
listing page. These directories publish the business's website prominently
and (unlike Google/DDG) don't captcha-wall EC2 IPs.

Flow (runs only when business.domain is empty):
  1. Build the Yelp search URL and the BBB search URL for the business
     name + city/state.
  2. Fetch the search page with a real Chrome UA, parse out the first
     result's listing URL.
  3. Fetch the listing page, extract the "website" / "visit website" link.
  4. HTTP-verify the discovered site against the business's phone + name
     (same strict rules as website_discovery — phone match MANDATORY when
     the business has a phone).
  5. On a verified hit: persist to business.domain and emit
     has_website=observed_yes with source='yelp' or 'bbb' so the draft
     generator can cite it.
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

# Directory domains we should never accept as "the website"
_DIRECTORY_DOMAINS = {
    "yelp.com", "m.yelp.com", "bbb.org", "yellowpages.com",
    "facebook.com", "instagram.com", "linkedin.com",
    "mapquest.com", "foursquare.com", "angi.com", "homeadvisor.com",
    "houzz.com", "nextdoor.com", "google.com", "bing.com",
    "manta.com", "superpages.com", "merchantcircle.com",
}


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


async def _get(client: httpx.AsyncClient, url: str) -> str | None:
    try:
        r = await client.get(url)
        if 200 <= r.status_code < 400:
            return r.text
    except Exception:
        pass
    return None


async def _yelp_candidate(client: httpx.AsyncClient, name: str, city: str, state: str) -> tuple[str | None, str | None]:
    """Return (website_url, listing_html) from the business's Yelp listing."""
    search_url = (
        f"https://www.yelp.com/search?find_desc={quote_plus(name)}"
        f"&find_loc={quote_plus(f'{city}, {state}')}"
    )
    search_html = await _get(client, search_url)
    if not search_html:
        return None, None
    m = re.search(r'href="(/biz/[^"]+)"', search_html)
    if not m:
        return None, None
    biz_url = f"https://www.yelp.com{m.group(1).split('?')[0]}"
    biz_html = await _get(client, biz_url)
    if not biz_html:
        return None, None
    website = None
    for pat in (
        r'yelp\.com/biz_redir\?url=([^"&]+)',
        r'"website":\s*"([^"]+)"',
        r'href="(https?://(?!(?:www\.)?yelp\.com)[^"]+)"[^>]*>\s*(?:Business website|Visit website)',
    ):
        m = re.search(pat, biz_html, re.IGNORECASE)
        if m:
            from urllib.parse import unquote
            raw = unquote(m.group(1))
            if raw.startswith("http"):
                website = raw
                break
    return website, biz_html


async def _yp_candidate(client: httpx.AsyncClient, name: str, city: str, state: str) -> tuple[str | None, str | None]:
    """Return (website_url, listing_html) from the YellowPages MIP page."""
    search_url = (
        f"https://www.yellowpages.com/search?search_terms={quote_plus(name)}"
        f"&geo_location_terms={quote_plus(f'{city}, {state}')}"
    )
    search_html = await _get(client, search_url)
    if not search_html:
        return None, None
    m = re.search(r'href="(/[^"]+/mip/[^"]+)"', search_html)
    if not m:
        return None, None
    mip_url = f"https://www.yellowpages.com{m.group(1).split('?')[0]}"
    mip_html = await _get(client, mip_url)
    if not mip_html:
        return None, None
    website = None
    for pat in (
        r'class="[^"]*(?:website-link|track-visit-website)[^"]*"[^>]*href="([^"]+)"',
        r'data-analytics="[^"]*website[^"]*"[^>]*href="([^"]+)"',
        r'<a\s+[^>]*href="(https?://(?!(?:www\.)?yellowpages\.com)[^"]+)"[^>]*>\s*(?:Visit Website|Website)',
    ):
        m = re.search(pat, mip_html, re.IGNORECASE)
        if m:
            website = m.group(1)
            break
    return website, mip_html


async def _bbb_candidate(client: httpx.AsyncClient, name: str, city: str, state: str) -> tuple[str | None, str | None]:
    """Return (website_url, listing_html) from the BBB business profile."""
    search_url = (
        f"https://www.bbb.org/search?find_country=USA"
        f"&find_entity=&find_id=&find_text={quote_plus(name)}"
        f"&find_loc={quote_plus(f'{city}, {state}')}"
    )
    search_html = await _get(client, search_url)
    if not search_html:
        return None, None
    m = re.search(r'href="(https?://www\.bbb\.org/us/[^"]+/profile/[^"]+)"', search_html)
    if not m:
        return None, None
    biz_html = await _get(client, m.group(1))
    if not biz_html:
        return None, None
    website = None
    for pat in (
        r'href="(https?://(?!(?:www\.)?bbb\.org)[^"]+)"[^>]*>\s*(?:Visit Website|Website)',
        r'<a[^>]*data-event-name="BusinessWebsite"[^>]*href="([^"]+)"',
    ):
        m = re.search(pat, biz_html, re.IGNORECASE)
        if m:
            website = m.group(1)
            break
    return website, biz_html


async def _verify_candidate(
    url: str, phone_last7: str | None, name_tokens: set[str]
) -> bool:
    """Same strict rules as website_discovery: phone match MANDATORY when
    the business has a phone, else ALL distinctive name tokens."""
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


_PHONE_RE = re.compile(r"(?:\+?1[\s\-.]?)?\(?([2-9]\d{2})\)?[\s\-.]?([2-9]\d{2})[\s\-.]?(\d{4})")
_REVIEW_COUNT_RE = re.compile(r"(\d[\d,]{0,7})\s*(?:reviews?|ratings?)", re.IGNORECASE)
_RATING_RE = re.compile(r"\"ratingValue\"\s*[:=]\s*\"?([0-5](?:\.\d)?)")
_HOURS_RE = re.compile(r"\b(hours?\s+of\s+operation|open\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)|closed|open\s+now|open\s+24\s+hours)\b", re.IGNORECASE)
_YEARS_RE = re.compile(r"(?:in\s+business|established|serving.*since|since)\s+(?:for\s+)?(?:(\d{1,3})\s+years?|(\d{4}))", re.IGNORECASE)


def _parse_listing_facts(html: str) -> dict:
    """Pull phone, review_count, rating, hours_present, years from a listing
    page's HTML. Pure regex — no LLM, no inference. Only fields the page
    literally shows get returned.
    """
    out: dict = {}
    m = _PHONE_RE.search(html)
    if m:
        out["phone_e164"] = f"+1{m.group(1)}{m.group(2)}{m.group(3)}"
    m = _REVIEW_COUNT_RE.search(html)
    if m:
        try:
            c = int(m.group(1).replace(",", ""))
            if 0 < c < 500_000:
                out["review_count"] = c
        except ValueError:
            pass
    m = _RATING_RE.search(html)
    if m:
        try:
            r = float(m.group(1))
            if 0 <= r <= 5:
                out["rating"] = r
        except ValueError:
            pass
    if _HOURS_RE.search(html):
        out["hours_present"] = True
    m = _YEARS_RE.search(html)
    if m:
        if m.group(1):
            try: out["years_in_business"] = int(m.group(1))
            except ValueError: pass
        elif m.group(2):
            try:
                from datetime import datetime
                out["years_in_business"] = max(0, datetime.now().year - int(m.group(2)))
            except (ValueError, OverflowError):
                pass
    return out


@detector
class YelpBbbDiscovery(Detector):
    name = "yelp_bbb_discovery"
    version = "2"  # bumped — extracts phone/reviews/hours/years in addition to website
    produces = (
        "has_website",
        "review_count",
        "hours_present",
        "years_in_business",
    )
    needs_render = False
    cost_cents = 0
    window_days = 14

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        events: list = []
        if ctx.domain:
            return DetectorResult(events=events, cost_cents=0)
        if not ctx.name:
            return DetectorResult(events=events, cost_cents=0)
        addr = ctx.address or {}
        city = (addr.get("city") or addr.get("locality") or "").strip()
        state = (addr.get("state") or addr.get("region") or "").strip()
        if not city:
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

        try:
            async with httpx.AsyncClient(
                timeout=15.0,
                headers={"User-Agent": _UA, "Accept": "text/html",
                         "Accept-Language": "en-US,en;q=0.9"},
                follow_redirects=True,
            ) as client:
                yelp_url, yelp_html = await _yelp_candidate(client, ctx.name, city, state)
                yp_url, yp_html = await _yp_candidate(client, ctx.name, city, state)
                bbb_url, bbb_html = await _bbb_candidate(client, ctx.name, city, state)
        except Exception as e:
            logger.info("yelp_bbb_discovery.search_failed", error=str(e))
            return DetectorResult(events=events, cost_cents=0)

        # For each source that returned HTML, extract and emit the facts it
        # publishes (phone, review count, hours, years) — no faked data; only
        # what's literally on the listing page. These emit regardless of
        # whether a website was also found, so a YP listing without a website
        # link still yields review_count etc.
        for source_tag, listing_html in (
            ("yelp", yelp_html),
            ("yellowpages", yp_html),
            ("bbb", bbb_html),
        ):
            if not listing_html:
                continue
            facts = _parse_listing_facts(listing_html)
            if facts.get("phone_e164"):
                # Only backfill phone to business.phone_e164 if the listing's
                # phone matches the business's existing one (sanity) OR the
                # business has no phone at all.
                try:
                    async with session_scope() as s:
                        biz = await s.get(Business, ctx.business_id)
                        if biz is not None and not biz.phone_e164:
                            biz.phone_e164 = facts["phone_e164"]
                except Exception as e:
                    logger.warning("yelp_bbb_discovery.phone_persist_failed",
                                   business_id=str(ctx.business_id), error=str(e))
            if facts.get("review_count"):
                events.append(self.ev(
                    ctx, signal="review_count", state="observed_yes",
                    value={"count": facts["review_count"], "rating": facts.get("rating")},
                    source=source_tag, confidence="high",
                ))
            if facts.get("hours_present"):
                events.append(self.ev(
                    ctx, signal="hours_present", state="observed_yes",
                    value={"marker": "listing_page"},
                    source=source_tag, confidence="medium",
                ))
            if facts.get("years_in_business") is not None:
                events.append(self.ev(
                    ctx, signal="years_in_business", state="observed_yes",
                    value={"years": facts["years_in_business"]},
                    source=source_tag, confidence="medium",
                ))

        for candidate, source_tag in (
            (yelp_url, "yelp"),
            (yp_url, "yellowpages"),
            (bbb_url, "bbb"),
        ):
            if not candidate:
                continue
            dom = _root_domain(candidate)
            if not dom or _is_directory(dom):
                continue
            if not await _verify_candidate(candidate, phone_last7, name_tokens):
                logger.info(
                    "yelp_bbb_discovery.unverified",
                    business_id=str(ctx.business_id),
                    source=source_tag, url=candidate,
                )
                continue
            # Phase 2.1 precision gate: Yelp/BBB/YP scrape found + verified
            # a candidate, but directory listings can point at the wrong
            # merchant on common names. Leave domain_confirmed_by NULL
            # until an operator confirms.
            try:
                async with session_scope() as s:
                    biz = await s.get(Business, ctx.business_id)
                    if biz is not None and not biz.domain:
                        biz.domain = dom
                        # Do NOT set domain_confirmed_by.
            except Exception as e:
                logger.warning(
                    "yelp_bbb_discovery.persist_failed",
                    business_id=str(ctx.business_id), error=str(e),
                )
            events.append(self.ev(
                ctx,
                signal="has_website",
                state="observed_yes",
                value={"domain": dom, "source_url": candidate},
                source=source_tag,
                source_url=candidate,
                confidence="high",
            ))
            logger.info(
                "yelp_bbb_discovery.found",
                business_id=str(ctx.business_id),
                source=source_tag, domain=dom,
            )
            return DetectorResult(events=events, cost_cents=0)

        return DetectorResult(events=events, cost_cents=0)
