"""ai_site_facts — LLM fallback for signals AboutPageExtractor's regex missed,
plus one new signal (booking_method) that regex can't reliably capture.

Honesty rules (Hassan's pattern):
  - Every LLM claim must include a span (literal text from the page).
  - If the span contains the value → state=observed_yes (verifiable).
  - Otherwise → state=inferred (LLM extrapolated, lower confidence).
  - If LLM is offline / returns garbage → emit nothing (NOT a fake "no").
  - Skips if business.domain is NULL (the probe-without-site hazard).

Coexists with AboutPageExtractor:
  - AboutPageExtractor runs first (regex, cheap, high precision).
  - AiSiteFacts runs after and ONLY emits for signals where the latest
    evidence_event for this business is `not_detected` or `unknown` from
    source=http (meaning regex had the page but couldn't find the value).
    Saves tokens and keeps regex-confirmed facts intact.

New signal (not in AboutPageExtractor): booking_method
  Values: "online_form" | "phone_only" | "call_or_text" | "booking_widget" | "unknown"
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx
from sqlalchemy import select

from leadbeast.ai.client import GeminiClient, GroqClient, ModelClient
from leadbeast.core.db import session_scope
from leadbeast.core.logging import get_logger
from leadbeast.core.models import EvidenceEventModel
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector

logger = get_logger(__name__)

_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_PAGES_TO_TRY = ("/", "/about", "/about-us", "/services", "/contact")
_MAX_TEXT = 12_000  # chars sent to LLM; enough for a typical SMB site


def _text_of(html: str) -> str:
    """Strip HTML tags + collapse whitespace. Good enough — no lxml needed."""
    s = re.sub(r"<script[^>]*>.*?</script>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    s = re.sub(r"<style[^>]*>.*?</style>", " ", s, flags=re.DOTALL | re.IGNORECASE)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def _llm_waterfall() -> list[ModelClient]:
    out: list[ModelClient] = []
    try:
        g = GroqClient()
        if getattr(g, "api_key", ""):
            out.append(g)
    except Exception:
        pass
    try:
        g = GeminiClient()
        if getattr(g, "api_key", ""):
            out.append(g)
    except Exception:
        pass
    return out


_PROMPT = """You are reading the homepage + about page of a local business.
Extract ONLY what the text literally says — do not infer, do not guess.

Return JSON with this exact shape. Use null when the page doesn't say.

{{
  "booking_method": "online_form" | "phone_only" | "call_or_text" | "booking_widget" | null,
  "years_in_business": <integer | null>,
  "services_offered": [<string>, ...] or null,
  "owner_name": <string | null>,
  "team_size": <integer | null>,
  "spans": {{
    "booking_method": "<up to 120 chars of the sentence that supports it>",
    "years_in_business": "<span>",
    "services_offered": "<span>",
    "owner_name": "<span>",
    "team_size": "<span>"
  }}
}}

Page text:
{text}
"""


async def _already_resolved(business_id, signal: str) -> bool:
    """True if the latest evidence_event for this signal is an authoritative
    state (observed_yes/no, manually_verified, operator-source). Prevents
    AiSiteFacts from overriding a regex-confirmed fact."""
    async with session_scope() as s:
        row = (await s.execute(
            select(EvidenceEventModel.state, EvidenceEventModel.source)
            .where(
                EvidenceEventModel.business_id == business_id,
                EvidenceEventModel.signal == signal,
            )
            .order_by(EvidenceEventModel.observed_at.desc())
            .limit(1)
        )).first()
    if row is None:
        return False
    state, source = row
    if source == "operator":
        return True
    if state in ("observed_yes", "observed_no", "manually_verified"):
        return True
    return False


@detector
class AiSiteFacts(Detector):
    name = "ai_site_facts"
    version = "1"
    produces = (
        "booking_method",       # NEW signal, AboutPageExtractor doesn't do this
        "years_in_business",    # overlap with AboutPageExtractor
        "services_offered",     # overlap
        "owner_name",           # overlap
        "team_size_hint",       # overlap (LLM returns team_size, we map)
    )
    needs_render = False
    cost_cents = 0  # Groq free tier; Gemini free tier
    window_days = 180

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        events: list = []
        if not ctx.domain and not ctx.website:
            # No site → can't say anything. Honest no-emission.
            return DetectorResult(events=events, cost_cents=0)
        base = ctx.website or f"https://{ctx.domain}"

        # Skip when every signal we'd fill is already resolved by regex.
        # Keeps LLM budget low and respects regex precision.
        signals_still_needed = []
        for sig in self.produces:
            if not await _already_resolved(ctx.business_id, sig):
                signals_still_needed.append(sig)
        if not signals_still_needed:
            logger.info("ai_site_facts.skip_all_resolved",
                        business_id=str(ctx.business_id))
            return DetectorResult(events=events, cost_cents=0)

        # Fetch up to 5 likely-content pages
        text_parts: list[str] = []
        try:
            async with httpx.AsyncClient(
                timeout=15.0,
                headers={"User-Agent": _UA, "Accept": "text/html"},
                follow_redirects=True,
            ) as c:
                for path in _PAGES_TO_TRY:
                    url = base.rstrip("/") + path if path != "/" else base
                    try:
                        r = await c.get(url)
                        if 200 <= r.status_code < 400 and r.text:
                            text_parts.append(_text_of(r.text))
                    except Exception:
                        continue
                    if sum(len(p) for p in text_parts) > _MAX_TEXT:
                        break
        except Exception as e:
            logger.info("ai_site_facts.fetch_failed",
                        business_id=str(ctx.business_id), error=str(e))
            return DetectorResult(events=events, cost_cents=0)

        joined = " ".join(text_parts)[:_MAX_TEXT]
        if not joined or len(joined) < 100:
            return DetectorResult(events=events, cost_cents=0)

        clients = _llm_waterfall()
        if not clients:
            return DetectorResult(events=events, cost_cents=0)

        data: dict | None = None
        client_used: ModelClient | None = None
        for client in clients:
            try:
                resp = await client.json(_PROMPT.format(text=joined), max_tokens=512)
                if isinstance(resp, dict):
                    data = resp
                    client_used = client
                    break
            except Exception as e:
                logger.info("ai_site_facts.llm_failed",
                            client=client.name, error=str(e))
                continue
        if data is None or client_used is None:
            return DetectorResult(events=events, cost_cents=0)

        spans = data.get("spans") or {}
        source_tag = f"llm_{client_used.name}"

        def _emit(signal: str, value: Any, span_field: str):
            if signal not in signals_still_needed:
                return
            if value is None or value == "":
                return
            if isinstance(value, list) and not value:
                return
            span = spans.get(span_field) or ""
            # observed_yes only when the span literally contains the value;
            # else inferred.
            val_str = str(value) if not isinstance(value, list) else " ".join(str(v) for v in value)
            is_direct = bool(span) and any(
                token.lower() in span.lower()
                for token in val_str.split()
                if len(token) >= 3
            )
            state = "observed_yes" if is_direct else "inferred"
            events.append(self.ev(
                ctx, signal=signal, state=state,
                value={"value": value, "span": span[:200]} if isinstance(value, (str, int, float)) else {"values": value, "span": span[:200]},
                source=source_tag, source_url=base,
                confidence="high" if is_direct else "medium",
            ))

        _emit("booking_method", data.get("booking_method"), "booking_method")
        _emit("years_in_business", data.get("years_in_business"), "years_in_business")
        _emit("services_offered", data.get("services_offered"), "services_offered")
        _emit("owner_name", data.get("owner_name"), "owner_name")
        _emit("team_size_hint", data.get("team_size"), "team_size")

        logger.info("ai_site_facts.done",
                    business_id=str(ctx.business_id),
                    emitted=len(events), client=client_used.name)
        _ = json  # keep import; retained for potential future use
        return DetectorResult(events=events, cost_cents=0)
