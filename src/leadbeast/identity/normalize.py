"""Normalize raw business attributes for matching (Dev Spec §11 step 1)."""

from __future__ import annotations

import re
from dataclasses import dataclass

import phonenumbers
import tldextract

_LEGAL_SUFFIXES = re.compile(
    r"\b(llc|inc|incorporated|corp|corporation|company|co|ltd|limited|lp|llp|pllc|pc)\.?\b",
    re.IGNORECASE,
)
_WHITESPACE = re.compile(r"\s+")
_NON_ALNUM = re.compile(r"[^a-z0-9 ]")
_COMMON_ABBREVS = {
    "&": "and",
    "svcs": "services",
    "svc": "service",
    "ctr": "center",
    "intl": "international",
    "mfg": "manufacturing",
}


@dataclass(frozen=True)
class Normalized:
    name: str
    first_token: str
    phone_e164: str | None
    domain: str | None
    postcode: str | None
    street: str | None
    city: str | None
    state: str | None


def _normalize_name(raw: str) -> tuple[str, str]:
    """Lowercase, strip legal suffixes, expand common abbreviations."""
    s = raw.lower()
    s = _LEGAL_SUFFIXES.sub("", s)
    for abbrev, full in _COMMON_ABBREVS.items():
        s = re.sub(rf"\b{re.escape(abbrev)}\b", full, s)
    s = _NON_ALNUM.sub(" ", s)
    s = _WHITESPACE.sub(" ", s).strip()
    first_token = s.split(" ", 1)[0] if s else ""
    return s, first_token


def _normalize_phone(raw: str | None, default_region: str = "US") -> str | None:
    if not raw:
        return None
    try:
        parsed = phonenumbers.parse(raw, default_region)
        if phonenumbers.is_valid_number(parsed):
            return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
    except phonenumbers.NumberParseException:
        return None
    return None


def _normalize_domain(raw: str | None) -> str | None:
    if not raw:
        return None
    extracted = tldextract.extract(raw.strip().lower())
    if extracted.registered_domain:
        return extracted.registered_domain
    return None


def normalize(
    *,
    name: str,
    phone: str | None = None,
    website: str | None = None,
    address: dict | None = None,
    postcode: str | None = None,
) -> Normalized:
    normalized_name, first_token = _normalize_name(name)
    addr = address or {}
    return Normalized(
        name=normalized_name,
        first_token=first_token,
        phone_e164=_normalize_phone(phone),
        domain=_normalize_domain(website),
        postcode=(postcode or addr.get("postcode") or addr.get("zip") or "").strip() or None,
        street=(addr.get("street") or "").strip() or None,
        city=(addr.get("city") or "").strip() or None,
        state=(addr.get("state") or "").strip() or None,
    )
