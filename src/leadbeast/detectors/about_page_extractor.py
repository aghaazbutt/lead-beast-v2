"""about_page_extractor — script-only extraction from a business's own site.

Rule R11 / Dec 13 decision D1 (spec v1.4 §13.3): the LLM must never fetch,
score, or extract facts. Scripts gather verified facts; the AI bot only
reads a ready evidence pack and writes.

This detector used to send fetched HTML to Groq. It now extracts the same
six signals (owner_name, owner_role, years_in_business, services_offered,
service_area_text, team_size_hint) with regex + light HTML parsing. Every
`inferred` event still carries its exact text span, so the evidence-event
DB CHECK (`inferred requires span IS NOT NULL`) is still honoured.

In-scope: crawls only the business's own site (S42 company_site). No API
cost, no AI call.
"""

from __future__ import annotations

import json
import re
from html import unescape
from typing import Any

import httpx

from leadbeast.core.logging import get_logger
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector

logger = get_logger(__name__)

# Pages to try in order. First successful fetch provides the About-page text;
# we also fetch the homepage for the "what do you offer" context.
_PATHS = ("", "about", "about-us", "team", "contact", "services", "our-story")

_MAX_TOTAL_PAGES = 3


# --------------------- HTML helpers ----------------------------------------

def _strip_html(html: str) -> str:
    html = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    html = re.sub(r"</(p|div|li|h[1-6]|br)>", "\n", html, flags=re.IGNORECASE)
    html = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
    html = re.sub(r"<[^>]+>", " ", html)
    html = unescape(html)
    html = re.sub(r"[ \t]+", " ", html)
    html = re.sub(r"\n\s*\n", "\n\n", html)
    return html.strip()


def _iter_jsonld(html: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in re.finditer(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html, flags=re.DOTALL | re.IGNORECASE,
    ):
        raw = m.group(1).strip()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(data, list):
            out.extend(d for d in data if isinstance(d, dict))
        elif isinstance(data, dict):
            out.append(data)
    return out


async def _fetch_pages(
    client: httpx.AsyncClient, base_url: str
) -> list[tuple[str, str, str]]:
    """Fetch up to _MAX_TOTAL_PAGES pages. Return (url, raw_html, text)."""
    collected: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for p in _PATHS:
        url = base_url.rstrip("/") + ("/" + p if p else "")
        if url in seen:
            continue
        seen.add(url)
        try:
            r = await client.get(url, follow_redirects=True)
        except httpx.HTTPError:
            continue
        if r.status_code != 200 or not r.text:
            continue
        text = _strip_html(r.text)
        if len(text) < 200:
            continue
        collected.append((str(r.url), r.text, text))
        if len(collected) >= _MAX_TOTAL_PAGES:
            break
    return collected


# --------------------- field extractors -----------------------------------
# Each returns (value, span, source_url) or (None, None, None).

_NAME_RE = r"[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3}"


def _ev(value: Any, span: str | None, source_url: str) -> tuple[Any, str | None, str]:
    if value is None or not span:
        return (None, None, source_url)
    return (value, span.strip()[:200], source_url)


def _extract_owner_from_jsonld(jsonld_list: list[dict], url: str) -> tuple[Any, str | None, str]:
    for d in jsonld_list:
        t = d.get("@type")
        if isinstance(t, list):
            t = t[0] if t else None
        if t in ("Person", "Organization", "LocalBusiness"):
            name = None
            role = None
            if t == "Person":
                name = d.get("name")
                role = d.get("jobTitle")
            else:
                founder = d.get("founder") or d.get("owner")
                if isinstance(founder, dict):
                    name = founder.get("name")
                    role = founder.get("jobTitle")
                elif isinstance(founder, str):
                    name = founder
            if name:
                return (name, name, url)
    return (None, None, url)


def _extract_owner(pages: list[tuple[str, str, str]]) -> dict[str, tuple[Any, str | None, str]]:
    """Return {owner_name: (v,span,url), owner_role: (v,span,url)}."""
    patterns = [
        # "Founded by John Doe, CEO"
        (r"Founded\s+by\s+(" + _NAME_RE + r")(?:,?\s+(?:a\s+)?([A-Za-z][A-Za-z\s/]{2,40}?))?\b",
         "name_role"),
        # "Owner: John Doe"
        (r"(?:Owner|Founder|CEO|President|Principal|Proprietor)\s*[:–-]\s*(" + _NAME_RE + r")", "name_only"),
        # "John Doe, Owner"
        (r"\b(" + _NAME_RE + r"),\s+(Owner|Founder|CEO|President|Principal|Proprietor|Managing\s+Director|Director)\b",
         "name_role"),
        # "Meet John Doe, our founder"
        (r"Meet\s+(" + _NAME_RE + r"),\s+our\s+(founder|owner|ceo|principal)", "name_role"),
    ]
    out = {"owner_name": (None, None, ""), "owner_role": (None, None, "")}
    for url, html, text in pages:
        j = _iter_jsonld(html)
        nm, sp, u = _extract_owner_from_jsonld(j, url)
        if nm and out["owner_name"][0] is None:
            out["owner_name"] = _ev(nm, sp, u)
        for pat, kind in patterns:
            for m in re.finditer(pat, text):
                span = text[max(0, m.start()-5):m.end()+5]
                if out["owner_name"][0] is None:
                    out["owner_name"] = _ev(m.group(1), span, url)
                if kind == "name_role" and m.lastindex and m.lastindex >= 2 and m.group(2):
                    role = m.group(2).strip().title()
                    if out["owner_role"][0] is None:
                        out["owner_role"] = _ev(role, span, url)
            if out["owner_name"][0] and out["owner_role"][0]:
                break
    return out


def _extract_years(pages: list[tuple[str, str, str]]) -> tuple[Any, str | None, str]:
    """Look for 'Since 1999' / 'Established 2007' / 'Over 20 years'."""
    patterns = [
        (r"(?:Since|Established|Est\.?|Founded\s+in)\s+(19\d{2}|20\d{2})",
         lambda m: 2026 - int(m.group(1))),
        (r"(?:Over|More than|For)\s+(\d{1,2})\s+years?\s+(?:of|in|serving|experience)",
         lambda m: int(m.group(1))),
        (r"(\d{1,2})\+?\s+years?\s+of\s+experience",
         lambda m: int(m.group(1))),
    ]
    for url, _, text in pages:
        for pat, extract in patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                try:
                    v = extract(m)
                    if 1 <= v <= 150:
                        return _ev(v, text[max(0, m.start()-5):m.end()+5], url)
                except ValueError:
                    continue
    return (None, None, "")


def _extract_services(pages: list[tuple[str, str, str]]) -> tuple[Any, str | None, str]:
    """Pull services from JSON-LD Service entries or <li> under a 'Services' heading."""
    services: list[str] = []
    span: str | None = None
    source: str = ""
    for url, html, text in pages:
        for d in _iter_jsonld(html):
            if d.get("@type") == "Service" and d.get("name"):
                services.append(str(d["name"]))
                span = span or str(d["name"])
                source = source or url
        if services:
            break
        # Heading + list heuristic
        m = re.search(
            r"<h[12345][^>]*>\s*(our\s+services|services|what\s+we\s+(do|offer))\s*</h[12345]>(.+?)(?=<h[12345])",
            html, flags=re.DOTALL | re.IGNORECASE,
        )
        if m:
            block = m.group(0)
            items = re.findall(r"<li[^>]*>(.+?)</li>", block, flags=re.DOTALL | re.IGNORECASE)
            for raw in items[:10]:
                cleaned = re.sub(r"<[^>]+>", " ", raw)
                cleaned = unescape(cleaned)
                cleaned = re.sub(r"\s+", " ", cleaned).strip()
                if 3 <= len(cleaned) <= 80:
                    services.append(cleaned)
            if services:
                span = m.group(1)
                source = url
                break
    if services:
        return (services[:10], span or ", ".join(services[:3]), source)
    return (None, None, "")


def _extract_service_area(pages: list[tuple[str, str, str]]) -> tuple[Any, str | None, str]:
    patterns = [
        r"(?:Serving|We\s+serve|Proudly\s+serving|Service\s+area:?)\s+([A-Z][A-Za-z\s,&\-]{3,80}?)(?:\.|\n|<|$)",
        r"located\s+in\s+([A-Z][A-Za-z\s,&\-]{3,60})",
    ]
    for url, _, text in pages:
        for pat in patterns:
            m = re.search(pat, text)
            if m:
                area = m.group(1).strip().rstrip(",")
                if 3 <= len(area) <= 100:
                    return _ev(area, text[max(0, m.start()-5):m.end()+5], url)
    return (None, None, "")


def _extract_team_size(pages: list[tuple[str, str, str]]) -> tuple[Any, str | None, str]:
    patterns = [
        r"(?:our\s+team\s+of|team\s+of|staff\s+of)\s+(\d{1,3})",
        r"(\d{1,3})\s+(?:technicians?|employees?|staff|team\s+members|professionals)",
    ]
    for url, _, text in pages:
        for pat in patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                n = int(m.group(1))
                if 1 <= n <= 5000:
                    return _ev(f"{n} team members", text[max(0, m.start()-5):m.end()+5], url)
    return (None, None, "")


@detector
class AboutPageExtractor(Detector):
    name = "about_page_extractor"
    version = "2"  # bumped — now script-only per R11/D1
    produces = (
        "owner_name",
        "owner_role",
        "years_in_business",
        "services_offered",
        "service_area_text",
        "team_size_hint",
    )
    needs_render = False
    cost_cents = 0  # no LLM
    window_days = 60

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        base = ctx.website or (f"https://{ctx.domain}" if ctx.domain else None)
        if not base:
            return DetectorResult(events=[self.unknown(ctx, sig, "no_url") for sig in self.produces])

        browser_ua = (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
        try:
            async with httpx.AsyncClient(
                timeout=20.0,
                headers={
                    "User-Agent": browser_ua,
                    "Accept": "text/html,application/xhtml+xml",
                    "Accept-Language": "en-US,en;q=0.9",
                },
                follow_redirects=True,
            ) as client:
                pages = await _fetch_pages(client, base)
        except Exception as e:
            return DetectorResult(events=[self.unknown(ctx, sig, f"fetch:{e}") for sig in self.produces])

        if not pages:
            return DetectorResult(events=[self.unknown(ctx, sig, "no_readable_pages") for sig in self.produces])

        owner = _extract_owner(pages)
        extracted: dict[str, tuple[Any, str | None, str]] = {
            "owner_name": owner["owner_name"],
            "owner_role": owner["owner_role"],
            "years_in_business": _extract_years(pages),
            "services_offered": _extract_services(pages),
            "service_area_text": _extract_service_area(pages),
            "team_size_hint": _extract_team_size(pages),
        }

        events = []
        for sig in self.produces:
            value, span, source_url = extracted[sig]
            if value is None or not span:
                events.append(self.ev(
                    ctx, signal=sig, state="not_detected", source="http",
                    source_url=source_url or base,
                    value={"reason": "no_match"},
                ))
                continue
            events.append(self.ev(
                ctx, signal=sig, state="inferred", source="http",
                source_url=source_url or base,
                value={"value": value, "extractor": "script_rules_v2"},
                span=span,
                confidence="medium",
            ))

        logger.info(
            "about_page_extractor.done",
            business=str(ctx.business_id),
            pages=len(pages),
            extracted=sum(1 for e in events if e.state == "inferred"),
        )
        return DetectorResult(events=events, cost_cents=self.cost_cents)
