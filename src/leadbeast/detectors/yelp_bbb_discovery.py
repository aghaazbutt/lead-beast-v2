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


async def _yelp_candidate(client: httpx.AsyncClient, name: str, city: str, state: str) -> str | None:
    """Find the Yelp listing for the business and return its outbound website."""
    search_url = (
        f"https://www.yelp.com/search?find_desc={quote_plus(name)}"
        f"&find_loc={quote_plus(f'{city}, {state}')}"
    )
    search_html = await _get(client, search_url)
    if not search_html:
        return None
    # First biz link on Yelp: /biz/<slug>
    m = re.search(r'href="(/biz/[^"]+)"', search_html)
    if not m:
        return None
    biz_url = f"https://www.yelp.com{m.group(1).split('?')[0]}"
    biz_html = await _get(client, biz_url)
    if not biz_html:
        return None
    # Yelp's "Business website" link — the outbound URL is wrapped in
    # yelp.com/biz_redir?url=<encoded>&...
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
                return raw
    return None


async def _yp_candidate(client: httpx.AsyncClient, name: str, city: str, state: str) -> str | None:
    """Find the YellowPages listing + extract the outbound website link.

    YP search URL: /search?search_terms=<name>&geo_location_terms=<city, state>
    Each result links to /<slug>/mip/<slug>-<id>. The MIP page shows a
    "Visit Website" button whose href is the business's real URL (wrapped
    in a trackable shortener for some listings).
    """
    search_url = (
        f"https://www.yellowpages.com/search?search_terms={quote_plus(name)}"
        f"&geo_location_terms={quote_plus(f'{city}, {state}')}"
    )
    search_html = await _get(client, search_url)
    if not search_html:
        return None
    # First MIP link — /<city>/mip/<slug>-<id>
    m = re.search(r'href="(/[^"]+/mip/[^"]+)"', search_html)
    if not m:
        return None
    mip_url = f"https://www.yellowpages.com{m.group(1).split('?')[0]}"
    mip_html = await _get(client, mip_url)
    if not mip_html:
        return None
    # YP exposes the outbound website in two common shapes:
    #  1. <a ... class="website-link" ... href="https://realsite.com">
    #  2. <a ... track-visit-website" ... href="https://realsite.com">
    # Older listings wrap via /gourl?... but the destination is in a data- attr.
    for pat in (
        r'class="[^"]*(?:website-link|track-visit-website)[^"]*"[^>]*href="([^"]+)"',
        r'data-analytics="[^"]*website[^"]*"[^>]*href="([^"]+)"',
        r'<a\s+[^>]*href="(https?://(?!(?:www\.)?yellowpages\.com)[^"]+)"[^>]*>\s*(?:Visit Website|Website)',
    ):
        m = re.search(pat, mip_html, re.IGNORECASE)
        if m:
            return m.group(1)
    return None


async def _bbb_candidate(client: httpx.AsyncClient, name: str, city: str, state: str) -> str | None:
    """Find the BBB listing and extract the outbound website link."""
    search_url = (
        f"https://www.bbb.org/search?find_country=USA"
        f"&find_entity=&find_id=&find_text={quote_plus(name)}"
        f"&find_loc={quote_plus(f'{city}, {state}')}"
    )
    search_html = await _get(client, search_url)
    if not search_html:
        return None
    # First business profile link — bbb.org/us/<state>/<city>/profile/<...>
    m = re.search(r'href="(https?://www\.bbb\.org/us/[^"]+/profile/[^"]+)"', search_html)
    if not m:
        return None
    biz_html = await _get(client, m.group(1))
    if not biz_html:
        return None
    # BBB shows a "Website" link with rel="noopener" to the business's URL
    for pat in (
        r'href="(https?://(?!(?:www\.)?bbb\.org)[^"]+)"[^>]*>\s*(?:Visit Website|Website)',
        r'<a[^>]*data-event-name="BusinessWebsite"[^>]*href="([^"]+)"',
    ):
        m = re.search(pat, biz_html, re.IGNORECASE)
        if m:
            return m.group(1)
    return None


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


@detector
class YelpBbbDiscovery(Detector):
    name = "yelp_bbb_discovery"
    version = "1"
    produces = ("has_website",)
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
                yelp_url = await _yelp_candidate(client, ctx.name, city, state)
                yp_url = await _yp_candidate(client, ctx.name, city, state)
                bbb_url = await _bbb_candidate(client, ctx.name, city, state)
        except Exception as e:
            logger.info("yelp_bbb_discovery.search_failed", error=str(e))
            return DetectorResult(events=events, cost_cents=0)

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
            try:
                async with session_scope() as s:
                    biz = await s.get(Business, ctx.business_id)
                    if biz is not None and not biz.domain:
                        biz.domain = dom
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
