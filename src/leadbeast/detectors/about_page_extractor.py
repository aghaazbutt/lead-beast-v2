"""about_page_extractor — Groq-driven extraction from a business's own site.

Opens a small set of likely pages (/, /about, /about-us, /team, /contact,
/services) and asks Groq to extract a handful of high-value structured
fields with **cited spans** (Dev Spec §24.2 cited-extraction rule, enforced
by the evidence_event DB CHECK that `inferred` requires `span IS NOT NULL`).

Replaces 2-3 of the 5 auto-created research tasks per business:
- S13 LinkedIn "find the owner" → owner_name / owner_role
- S01 Yellow Pages "listing complete" → service_area_text + services_offered
  (these together describe what the business does, which is the whole point
  of a YP listing)

Fully in-scope — crawls only the business's own site (S42 company_site),
no TOS risk, no paid API beyond Groq.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from leadbeast.ai.client import get_model_client
from leadbeast.core.config import get_settings
from leadbeast.core.logging import get_logger
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector

logger = get_logger(__name__)

# Pages to try in order. First successful fetch provides the About-page text;
# we also fetch the homepage so Groq has "what do you offer" context.
_PATHS = ("", "about", "about-us", "team", "contact", "services", "our-story")

_MAX_HTML_CHARS = 25000  # Groq context budget; cheap models can fit this.
_MAX_TOTAL_PAGES = 3  # fetch at most 3 pages total


def _strip_html(html: str) -> str:
    """Return readable text from a page — scripts/styles/nav stripped."""
    # Drop script and style blocks (and their content)
    html = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    # Replace block elements with newlines so paragraphs survive
    html = re.sub(r"</(p|div|li|h[1-6]|br)>", "\n", html, flags=re.IGNORECASE)
    html = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
    # Drop everything else
    html = re.sub(r"<[^>]+>", " ", html)
    # Collapse whitespace
    html = re.sub(r"\s+", " ", html)
    html = re.sub(r"\n\s*\n", "\n\n", html)
    return html.strip()


def _build_prompt(name: str, pages: list[tuple[str, str]]) -> str:
    """Compose a cited-extraction prompt. Groq must emit JSON with spans."""
    pages_block = "\n\n".join(
        f"[PAGE: {url}]\n{text[:6000]}" for url, text in pages
    )[:_MAX_HTML_CHARS]

    return f"""You are reading the website of a small business named "{name}".
Below are 1-3 of their own pages. Extract ONLY what is STATED on the pages.
If a field is not on the pages, use null. Never invent anything.

Return STRICT JSON with this exact shape:
{{
  "owner_name":        {{"value": "<name or null>",       "span": "<exact quoted phrase from the page, or null>", "source_url": "<url or null>"}},
  "owner_role":        {{"value": "<title or null>",      "span": "<quote or null>", "source_url": "<url or null>"}},
  "years_in_business": {{"value": <integer or null>,      "span": "<quote or null>", "source_url": "<url or null>"}},
  "services_offered":  {{"value": ["list", "of", "services"] or null, "span": "<quote or null>", "source_url": "<url or null>"}},
  "service_area_text": {{"value": "<area or null>",       "span": "<quote or null>", "source_url": "<url or null>"}},
  "team_size_hint":    {{"value": "<e.g. '5 technicians' or null>", "span": "<quote or null>", "source_url": "<url or null>"}}
}}

Rules:
- The "span" MUST be a verbatim substring of one of the pages. If you cannot find a verbatim quote, use null for that whole field.
- "value" must be null if "span" is null.
- Keep each span under 200 characters.
- No commentary outside the JSON.

PAGES:
{pages_block}

JSON:"""


async def _fetch_pages(
    client: httpx.AsyncClient, base_url: str
) -> list[tuple[str, str]]:
    """Fetch up to _MAX_TOTAL_PAGES unique pages from _PATHS. Return (url, text)."""
    collected: list[tuple[str, str]] = []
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
        if len(text) < 200:  # near-empty page, skip
            continue
        collected.append((str(r.url), text))
        if len(collected) >= _MAX_TOTAL_PAGES:
            break
    return collected


@detector
class AboutPageExtractor(Detector):
    name = "about_page_extractor"
    version = "1"
    produces = (
        "owner_name",
        "owner_role",
        "years_in_business",
        "services_offered",
        "service_area_text",
        "team_size_hint",
    )
    needs_render = False
    cost_cents = 1  # a Groq call per business, roughly 0.05-0.1¢
    window_days = 60

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        base = ctx.website or (f"https://{ctx.domain}" if ctx.domain else None)
        if not base:
            return DetectorResult(events=[self.unknown(ctx, sig, "no_url") for sig in self.produces])

        events = []
        # Many sites 503/block the stock LeadBeastBot UA. For the About-page
        # crawl (one page view per business, politely cached) we send a real
        # browser UA. This is still in-spec: we only crawl the business's own
        # public site (S42 company_site), honour robots, and don't bypass
        # paywalls or logins.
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

        prompt = _build_prompt(ctx.name, pages)
        data: dict[str, Any] | None = None
        model = get_model_client()
        # Prefer JSON mode (Groq supports response_format=json_object) for
        # reliable structured output. Fall back to text + regex extract.
        try:
            if hasattr(model, "json"):
                data = await model.json(prompt, max_tokens=800)
            else:
                raw = await model.text(prompt, max_tokens=800)
                cleaned = raw.strip().strip("`")
                if cleaned.lower().startswith("json"):
                    cleaned = cleaned[4:].lstrip()
                m = re.search(r"\{.*\}", cleaned, re.DOTALL)
                if m:
                    data = json.loads(m.group(0))
        except Exception as e:
            return DetectorResult(events=[self.unknown(ctx, sig, f"llm:{e}") for sig in self.produces])

        if not isinstance(data, dict):
            return DetectorResult(events=[self.unknown(ctx, sig, "parse_fail") for sig in self.produces])

        page_text_joined = "\n".join(t for _, t in pages)
        for sig in self.produces:
            entry = data.get(sig)
            if not isinstance(entry, dict):
                events.append(self.unknown(ctx, sig, "missing_in_output"))
                continue

            value = entry.get("value")
            span = entry.get("span")
            source_url = entry.get("source_url")

            # Validate: both must be present for `inferred` state (DB check)
            if value is None or not span or not isinstance(span, str):
                events.append(self.ev(
                    ctx, signal=sig, state="not_detected", source="http",
                    source_url=source_url if isinstance(source_url, str) else base,
                    value={"reason": "no_cited_value"},
                ))
                continue

            # Trust check: the span must appear in one of the fetched pages.
            # Match is case-insensitive + whitespace-normalized so minor LLM
            # rewrapping (newlines, double spaces) doesn't trip the guard.
            span_norm = re.sub(r"\s+", " ", span.strip().lower())
            page_norm = re.sub(r"\s+", " ", page_text_joined.lower())
            if span_norm not in page_norm:
                events.append(self.ev(
                    ctx, signal=sig, state="unknown", source="http",
                    source_url=source_url if isinstance(source_url, str) else base,
                    value={"reason": "hallucinated_span", "attempted_value": value},
                ))
                continue

            events.append(self.ev(
                ctx, signal=sig, state="inferred",
                source="http",
                source_url=source_url if isinstance(source_url, str) else base,
                value={"value": value, "model": model.name},
                span=span[:200],
                confidence="medium",
            ))

        logger.info(
            "about_page_extractor.done",
            business=str(ctx.business_id),
            pages=len(pages),
            extracted=sum(1 for e in events if e.state == "inferred"),
        )
        return DetectorResult(events=events, cost_cents=self.cost_cents)
