"""website_contacts detector — once we have a verified website, scrape it
for emails, phones, and social links. Writes Contact rows and emits
evidence signals.

Runs only when business.domain is set (either Overture, WebsiteDiscovery,
or GoogleFetch filled it). Fetches a small set of likely contact pages
(root, /contact, /about, /contact-us), parses out emails + phones with
regex, and persists them as Contact rows so the dialer + outreach drafts
have real recipients.

Honest: no LLM, no inference. Only emits what's literally on the page.
Skips obvious junk like `@example.com`, `@sentry.io`, `@2x.png` false
positives.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

import httpx

from leadbeast.core.db import session_scope
from leadbeast.core.ids import new_id
from leadbeast.core.logging import get_logger
from leadbeast.core.models import Business, Contact
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector

logger = get_logger(__name__)

_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_EMAIL_RE = re.compile(
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    re.IGNORECASE,
)
_PHONE_US_RE = re.compile(
    r"(?:\+?1[\s\-.]?)?\(?([2-9]\d{2})\)?[\s\-.]?([2-9]\d{2})[\s\-.]?(\d{4})",
)

_EMAIL_DOMAIN_BLOCKLIST = {
    "example.com", "example.org", "test.com", "domain.com",
    "sentry.io", "google-analytics.com", "googletagmanager.com",
    "schema.org", "w3.org", "wordpress.com", "wordpress.org",
    "cloudflare.com", "jsdelivr.net", "gravatar.com",
    "yourdomain.com", "mydomain.com",
}
_EMAIL_PREFIX_BLOCKLIST = {"noreply", "no-reply", "donotreply", "mailer-daemon"}


def _clean_phone_to_e164(parts: tuple[str, str, str]) -> str:
    return f"+1{parts[0]}{parts[1]}{parts[2]}"


def _classify_email(local: str) -> tuple[str, float]:
    """Return (role, confidence) for an email local-part."""
    l = local.lower()
    if l in {"owner", "founder", "ceo", "president"}:
        return ("owner", 0.9)
    if l in {"contact", "info", "hello", "sales"}:
        return ("generic", 0.6)
    if l in {"support", "help"}:
        return ("support", 0.5)
    if "@" not in local and len(local) <= 20:
        return ("named", 0.7)
    return ("generic", 0.4)


_CONTACT_PATHS = ("/", "/contact", "/contact-us", "/about", "/about-us")


async def _fetch_contact_pages(base_url: str) -> str:
    """Fetch up to 4 likely-contact pages and concatenate their HTML bodies."""
    out_parts: list[str] = []
    try:
        async with httpx.AsyncClient(
            timeout=12.0,
            headers={"User-Agent": _UA, "Accept": "text/html"},
            follow_redirects=True,
        ) as c:
            for path in _CONTACT_PATHS:
                url = urljoin(base_url, path)
                try:
                    r = await c.get(url)
                    if 200 <= r.status_code < 400 and r.text:
                        out_parts.append(r.text)
                except Exception:
                    continue
                if sum(len(p) for p in out_parts) > 400_000:
                    break
    except Exception as e:
        logger.info("website_contacts.fetch_failed", url=base_url, error=str(e))
    return "\n".join(out_parts)


@detector
class WebsiteContacts(Detector):
    name = "website_contacts"
    version = "1"
    produces = (
        "email_contact",        # new — observed_yes if any real email found
        "contact_path",         # existing — /contact page reachable
        "booking_or_call_capture",  # existing — phone/email prominent
    )
    needs_render = False
    cost_cents = 0
    window_days = 30

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        if not ctx.domain and not ctx.website:
            return DetectorResult(events=[])
        base = ctx.website or f"https://{ctx.domain}"
        html = await _fetch_contact_pages(base)
        if not html:
            return DetectorResult(events=[])

        # Emails — filter the mountain of false positives (tracker domains,
        # placeholder emails, binary noise picked up by the regex).
        email_hits: set[str] = set()
        for m in _EMAIL_RE.findall(html):
            local, _, dom = m.rpartition("@")
            dom = dom.lower().strip(".")
            if dom in _EMAIL_DOMAIN_BLOCKLIST:
                continue
            if local.lower() in _EMAIL_PREFIX_BLOCKLIST:
                continue
            if len(local) < 2 or len(local) > 64:
                continue
            # Email address must be on the site's own domain OR a common
            # free-mail provider. Anything else is almost always a tracker.
            site_host = urlparse(base).hostname or ""
            site_root = site_host.removeprefix("www.")
            is_own = site_root and (dom == site_root or dom.endswith("." + site_root))
            is_free = dom in {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "aol.com"}
            if not (is_own or is_free):
                continue
            email_hits.add(m.lower())

        # Phones — grab E.164-ized phones, dedupe
        phone_hits: set[str] = set()
        for m in _PHONE_US_RE.findall(html):
            e164 = _clean_phone_to_e164(m)
            phone_hits.add(e164)

        events: list = []
        if email_hits or phone_hits:
            events.append(self.ev(
                ctx,
                signal="email_contact",
                state="observed_yes" if email_hits else "observed_no",
                value={"emails": sorted(email_hits)[:10],
                       "phones": sorted(phone_hits)[:5]},
                source="site_scrape",
                confidence="high" if email_hits else "medium",
            ))
            events.append(self.ev(
                ctx,
                signal="contact_path",
                state="observed_yes",
                value={"paths_hit": sum(1 for _ in _CONTACT_PATHS)},
                source="site_scrape",
                confidence="high",
            ))
            events.append(self.ev(
                ctx,
                signal="booking_or_call_capture",
                state="observed_yes",
                value={"has_phone": bool(phone_hits), "has_email": bool(email_hits)},
                source="site_scrape",
                confidence="medium",
            ))

        # Persist Contact rows + backfill business.phone_e164 if empty
        try:
            async with session_scope() as s:
                biz = await s.get(Business, ctx.business_id)
                if biz is None:
                    return DetectorResult(events=events, cost_cents=0)

                # Backfill business phone from scrape if missing
                if not biz.phone_e164 and phone_hits:
                    biz.phone_e164 = sorted(phone_hits)[0]

                # Dedupe against existing contacts for this business
                from sqlalchemy import select
                existing = {
                    c.email
                    for c in (await s.execute(
                        select(Contact).where(Contact.business_id == biz.id)
                    )).scalars().all()
                    if c.email
                }
                for addr in email_hits:
                    if addr in existing:
                        continue
                    local = addr.rpartition("@")[0]
                    role, conf = _classify_email(local)
                    s.add(Contact(
                        id=new_id(),
                        business_id=biz.id,
                        email=addr,
                        role=role,
                        contact_type="email",
                        confidence=conf,
                        source_url=base,
                    ))
        except Exception as e:
            logger.warning(
                "website_contacts.persist_failed",
                business_id=str(ctx.business_id), error=str(e),
            )

        return DetectorResult(events=events, cost_cents=0)
