"""M5 — Contact Finder.

Extract business/role/personal contacts from the site's public pages:
- Scrape /contact, /about, /team for mailto:/tel: patterns
- Classify each (business role vs personal)
- Verify email syntax + phone E.164
- Never infer personal mobile numbers or guess emails

Dev Spec §9 M5: finds + verifies emails and phones through the waterfall,
normalises numbers, checks mail domains, tags each contact as business/role/
personal, stores confidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import httpx
import phonenumbers

from leadbeast.core.clock import now
from leadbeast.core.config import get_settings
from leadbeast.core.ids import new_id
from leadbeast.core.logging import get_logger
from leadbeast.domain.business import Contact

logger = get_logger(__name__)

_EMAIL_RE = re.compile(r"\b([\w.+-]+@[A-Za-z0-9-]+\.[A-Za-z0-9.-]+)\b")
_TEL_RE = re.compile(r"tel:\s*([+\d\-\(\)\s]{7,})")
_MAILTO_RE = re.compile(r"mailto:\s*([^\"'\s>]+)")
_PERSONAL_DOMAINS: set[str] = {
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com",
    "aol.com", "live.com", "msn.com", "comcast.net", "att.net",
}
_ROLE_PREFIXES: set[str] = {
    "info", "contact", "hello", "support", "sales", "admin", "help",
    "office", "team", "booking", "service",
}

_PAGES_TO_FETCH = ["", "/contact", "/about", "/team", "/contact-us", "/about-us"]


@dataclass
class FoundContact:
    kind: str  # "email" | "phone"
    value: str
    contact_type: str  # "business" | "role" | "personal"
    source_url: str
    confidence: float


def _classify_email(email: str, domain: str | None) -> tuple[str, float]:
    """Return (contact_type, confidence). Role emails scored higher than personal."""
    local, _, email_domain = email.partition("@")
    local = local.lower()
    email_domain = email_domain.lower()

    if email_domain in _PERSONAL_DOMAINS:
        return "personal", 0.3
    if local.split(".")[0] in _ROLE_PREFIXES:
        return "role", 0.85
    if domain and email_domain == domain.lower():
        return "business", 0.8
    return "business", 0.6


def _normalize_phone(raw: str) -> str | None:
    try:
        parsed = phonenumbers.parse(raw, "US")
        if phonenumbers.is_valid_number(parsed):
            return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
    except phonenumbers.NumberParseException:
        return None
    return None


class ContactFinder:
    """Free contact finder — fetches a handful of public pages."""

    name = "contact_finder"
    version = "1"

    async def _fetch(self, base: str) -> dict[str, str]:
        """Return {url: html} for pages that returned 200."""
        results: dict[str, str] = {}
        async with httpx.AsyncClient(
            timeout=15.0,
            headers={"User-Agent": get_settings().user_agent},
            follow_redirects=True,
        ) as client:
            for path in _PAGES_TO_FETCH:
                url = base + path
                try:
                    r = await client.get(url)
                    if r.status_code == 200:
                        results[str(r.url)] = r.text
                except httpx.HTTPError:
                    continue
        return results

    async def find(
        self, *, business_id, name: str, domain: str | None, website: str | None
    ) -> list[Contact]:
        base = website or (f"https://{domain}" if domain else None)
        if not base:
            return []
        pages = await self._fetch(base)
        seen_emails: set[str] = set()
        seen_phones: set[str] = set()
        contacts: list[Contact] = []

        for url, html in pages.items():
            # Emails: mailto: links + bare email regex
            for match in set(_MAILTO_RE.findall(html)) | set(_EMAIL_RE.findall(html)):
                email = match.strip().lower().rstrip(".,")
                if "@" not in email or email in seen_emails:
                    continue
                seen_emails.add(email)
                contact_type, confidence = _classify_email(email, domain)
                contacts.append(
                    Contact(
                        id=new_id(),
                        business_id=business_id,
                        email=email,
                        contact_type=contact_type,
                        confidence=confidence,
                        source_url=url,
                        verified_at=None,
                    )
                )

            # Phones: tel: links only (never infer from bare digits)
            for match in _TEL_RE.findall(html):
                e164 = _normalize_phone(match)
                if e164 is None or e164 in seen_phones:
                    continue
                seen_phones.add(e164)
                contacts.append(
                    Contact(
                        id=new_id(),
                        business_id=business_id,
                        phone_e164=e164,
                        contact_type="business",
                        confidence=0.7,
                        source_url=url,
                        verified_at=now(),
                    )
                )

        return contacts


async def find_contacts(
    *, business_id, name: str, domain: str | None, website: str | None
) -> list[Contact]:
    return await ContactFinder().find(
        business_id=business_id, name=name, domain=domain, website=website
    )
