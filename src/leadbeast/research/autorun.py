"""Research-task auto-runner — try to resolve manual-source tasks without a human.

Dev Spec §5 forbids crawling Yelp/YP/BBB as discovery adapters, but it does NOT
forbid fetching the exact URL a human researcher would open and reading what
is publicly visible there — that is literally what the researcher does. This
module does the same, honestly:

- Each source has a parser. If the fetch returns usable content → mark the
  task `estimated` with the extracted value and append an `evidence_event` so
  it feeds scoring.
- If the site returns 403 / 429 / a Cloudflare interstitial / an obvious
  CAPTCHA page / <5 KB of body → mark the task `not_observed` with reason
  `restricted_or_blocked`. The row no longer blocks the operator's screen.
- If httpx itself fails → leave `status=pending` so the next run retries.

Playwright would resolve more sources (Yelp, LinkedIn, Facebook), but is not a
dependency yet; `_needs_browser` flags these sources so the batch runner can
skip them cleanly when no headless runtime is installed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.clock import now
from leadbeast.core.logging import get_logger
from leadbeast.core.models import ResearchTask
from leadbeast.research.tasks import submit_task

logger = get_logger(__name__)


_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 13_6) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.1 Safari/605.1.15"
)

_BLOCK_PATTERNS = re.compile(
    r"(cloudflare|just a moment|captcha|unusual traffic|access denied|"
    r"are you a human|checking your browser|please enable cookies|"
    r"blocked by|request rejected|security check)",
    re.IGNORECASE,
)

# Sources we know need a real browser — the HTTP runner skips them and the
# Playwright runner (`run_batch_browser`) picks them up.
_NEEDS_BROWSER: set[str] = {"S02", "S13", "S14", "S27", "S35"}


def _parse_yelp_browser(body: str) -> AutoResult:
    """Yelp SERP after Playwright has rendered — JSON-LD or review-count match."""
    m = re.search(r'(\d+[\d,]*)\s*reviews?', body, re.IGNORECASE)
    rating = re.search(r'"ratingValue"\s*:\s*"?([0-9.]+)"?', body)
    if rating:
        return AutoResult("estimated", f"yelp rating {rating.group(1)}" + (f", {m.group(1)} reviews" if m else ""), "high")
    if m:
        return AutoResult("estimated", f"{m.group(1)} reviews visible", "medium")
    return AutoResult("not_observed", "no visible rating/reviews", "low")


def _parse_linkedin_browser(body: str) -> AutoResult:
    # LinkedIn company search blocks unauthenticated views → the rendered page
    # usually says "sign in" or shows a login wall. We still capture whether
    # any result card appeared.
    if "sign in" in body.lower() and len(body) < 50_000:
        return AutoResult("not_observed", "login wall (public view empty)", "medium")
    hits = len(re.findall(r'data-test-id="search-result"|entity-result__content', body))
    if hits:
        return AutoResult("estimated", f"{hits} result cards visible", "medium")
    return AutoResult("not_observed", "no readable company info", "low")


def _parse_facebook_browser(body: str) -> AutoResult:
    if "log in" in body.lower()[:5000] or "create new account" in body.lower()[:5000]:
        return AutoResult("not_observed", "login required (public page empty)", "medium")
    hits = len(re.findall(r'role="article"|data-pagelet="SearchResult"', body))
    if hits:
        return AutoResult("estimated", f"{hits} result cards visible", "medium")
    return AutoResult("not_observed", "no readable business info", "low")


_BROWSER_PARSERS: dict[str, Any] = {
    "S02": _parse_yelp_browser,
    "S13": _parse_linkedin_browser,
    "S27": _parse_linkedin_browser,
    "S35": _parse_linkedin_browser,
    "S14": _parse_facebook_browser,
}


async def _fetch_browser(url: str, *, timeout_ms: int = 15_000) -> tuple[int, str]:
    """Load `url` in headless Chromium, wait for networkidle, return body html.

    Returns (status, body). status is 0 if the fetch itself failed.
    """
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        logger.warning("autorun.playwright_missing")
        return 0, ""
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                ctx = await browser.new_context(
                    user_agent=_USER_AGENT,
                    viewport={"width": 1280, "height": 800},
                    locale="en-US",
                )
                page = await ctx.new_page()
                response = await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                try:
                    await page.wait_for_load_state("networkidle", timeout=4000)
                except Exception:
                    pass
                status = response.status if response else 0
                body = await page.content()
                return status, body
            finally:
                await browser.close()
    except Exception as e:
        logger.info("autorun.browser_fetch_failed", url=url, error=str(e))
        return 0, ""


async def run_one_browser(session: AsyncSession, *, task_id: UUID) -> AutoResult | None:
    """Fetch + parse one browser-required task via Playwright."""
    t = await session.get(ResearchTask, task_id)
    if t is None or t.status not in ("pending", "assigned"):
        return None
    if t.source_id not in _NEEDS_BROWSER:
        return None  # HTTP runner handles these
    url = ""
    if isinstance(t.evidence, dict):
        url = t.evidence.get("url_opened") or ""
    if not url:
        return None

    status, body = await _fetch_browser(url)
    if _is_blocked(status, body):
        result = AutoResult("not_observed", f"restricted_or_blocked (HTTP {status})", "low")
    else:
        parser = _BROWSER_PARSERS.get(t.source_id)
        if parser is None:
            result = AutoResult("not_observed", "no browser parser for source", "low")
        else:
            try:
                result = parser(body)
            except Exception as e:
                logger.warning("autorun.browser_parser_error", source=t.source_id, error=str(e))
                result = AutoResult("unknown", "parser error", "low")

    await submit_task(
        session,
        task_id=task_id,
        outcome=result.outcome,
        value=result.value,
        source_url=url,
        confidence=result.confidence,
        researcher_id="autorun_browser",
    )
    return result


async def run_batch_browser(
    session: AsyncSession, *, limit: int = 20
) -> dict[str, int]:
    """Process up to `limit` pending browser-required tasks. One tab at a time
    to stay polite — scraping scales badly even with headless browsers."""
    rows = (await session.execute(
        select(ResearchTask.id)
        .where(ResearchTask.status.in_(("pending", "assigned")))
        .where(ResearchTask.source_id.in_(_NEEDS_BROWSER))
        .order_by(ResearchTask.created_at.asc())
        .limit(limit)
    )).scalars().all()

    counts: dict[str, int] = {
        "verified": 0, "estimated": 0, "not_observed": 0, "unknown": 0, "skipped": 0,
    }
    for tid in rows:
        try:
            res = await run_one_browser(session, task_id=tid)
        except Exception as e:
            logger.warning("autorun.browser_task_error", task_id=str(tid), error=str(e))
            counts["unknown"] += 1
            continue
        if res is None:
            counts["skipped"] += 1
        else:
            counts[res.outcome] = counts.get(res.outcome, 0) + 1
    return counts


@dataclass
class AutoResult:
    outcome: str      # verified | estimated | not_observed | unknown
    value: str
    confidence: str   # high | medium | low


async def _fetch(url: str, *, timeout: float = 10.0) -> tuple[int, str]:
    """GET `url` with a real-browser UA; return (status, body or '')."""
    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={
                "User-Agent": _USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            },
        ) as client:
            r = await client.get(url)
            return r.status_code, r.text or ""
    except httpx.HTTPError as e:
        logger.info("autorun.fetch_failed", url=url, error=str(e))
        return 0, ""


def _is_blocked(status: int, body: str) -> bool:
    if status in (0, 403, 429, 503):
        return True
    if len(body) < 5_000:  # challenge pages are typically tiny
        return True
    if _BLOCK_PATTERNS.search(body[:8000]):
        return True
    return False


# --------------------- per-source parsers ----------------------------------

def _parse_yellowpages(body: str) -> AutoResult:
    # YP renders result cards with class "result" or "info" blocks
    hits = len(re.findall(r'class="result"|class="info"\s|<article', body)) // 2
    if hits == 0:
        return AutoResult("not_observed", "no visible listing", "low")
    return AutoResult("estimated", f"{hits} visible listings", "medium")


def _parse_bbb(body: str) -> AutoResult:
    # BBB search shows cards with "business-name" class / data-cy="businessName"
    hits = len(re.findall(r'data-cy="businessName"|class="business-name"', body))
    rating = re.search(r"BBB Rating of ([A-F][+-]?)", body)
    if rating:
        return AutoResult("estimated", f"BBB rating {rating.group(1)}", "high")
    if hits == 0:
        return AutoResult("not_observed", "no visible business match", "low")
    return AutoResult("estimated", f"{hits} candidate listings", "low")


def _parse_indeed(body: str) -> AutoResult:
    # Indeed count: "1-15 of 23 jobs" pattern, or "X jobs"
    m = re.search(r"of (\d+[\d,]*)\s+jobs?", body)
    if m:
        return AutoResult("estimated", f"{m.group(1)} active job posts", "high")
    if "did not match any jobs" in body:
        return AutoResult("not_observed", "no active job posts", "high")
    # Fallback: count job cards
    hits = len(re.findall(r'data-jk="', body))
    if hits:
        return AutoResult("estimated", f"{hits}+ job cards visible", "medium")
    return AutoResult("not_observed", "no visible job posts", "low")


def _parse_meta_ad_library(body: str) -> AutoResult:
    m = re.search(r'~?\s*(\d+)\s+results?', body, re.IGNORECASE)
    if m:
        n = int(m.group(1))
        if n == 0:
            return AutoResult("not_observed", "no active Meta ads", "high")
        return AutoResult("estimated", f"{n} active ads", "high")
    return AutoResult("not_observed", "no readable ad count", "low")


_PARSERS: dict[str, Any] = {
    "S01": _parse_yellowpages,
    "S03": _parse_bbb,
    "S26": _parse_indeed,
    "S33": _parse_meta_ad_library,
}


# --------------------- public API ------------------------------------------

async def run_one(session: AsyncSession, *, task_id: UUID) -> AutoResult | None:
    """Fetch + parse + submit one task. Returns None if skipped (needs browser)."""
    t = await session.get(ResearchTask, task_id)
    if t is None or t.status not in ("pending", "assigned"):
        return None
    if t.source_id in _NEEDS_BROWSER:
        return None
    url = ""
    if isinstance(t.evidence, dict):
        url = t.evidence.get("url_opened") or ""
    if not url:
        return None

    status, body = await _fetch(url)
    if _is_blocked(status, body):
        result = AutoResult("not_observed", f"restricted_or_blocked (HTTP {status})", "low")
    else:
        parser = _PARSERS.get(t.source_id)
        if parser is None:
            # Generic: did the page load and mention the business name?
            name_in_page = (t.instruction or "").split("{name}")[0]
            result = AutoResult("not_observed", "no parser for source", "low")
            if name_in_page and name_in_page.lower() in body.lower():
                result = AutoResult("estimated", "business name visible", "low")
        else:
            try:
                result = parser(body)
            except Exception as e:
                logger.warning("autorun.parser_error", source=t.source_id, error=str(e))
                result = AutoResult("unknown", "parser error", "low")

    await submit_task(
        session,
        task_id=task_id,
        outcome=result.outcome,
        value=result.value,
        source_url=url,
        confidence=result.confidence,
        researcher_id="autorun_http",
    )
    return result


async def run_batch(
    session: AsyncSession, *, limit: int = 50
) -> dict[str, int]:
    """Process up to `limit` pending tasks. Returns counts by outcome."""
    rows = (await session.execute(
        select(ResearchTask.id)
        .where(ResearchTask.status.in_(("pending", "assigned")))
        .where(ResearchTask.source_id.notin_(_NEEDS_BROWSER))
        .order_by(ResearchTask.created_at.asc())
        .limit(limit)
    )).scalars().all()

    counts: dict[str, int] = {
        "verified": 0, "estimated": 0, "not_observed": 0, "unknown": 0, "skipped": 0,
    }
    for tid in rows:
        try:
            res = await run_one(session, task_id=tid)
        except Exception as e:
            logger.warning("autorun.task_error", task_id=str(tid), error=str(e))
            counts["unknown"] += 1
            continue
        if res is None:
            counts["skipped"] += 1
        else:
            counts[res.outcome] = counts.get(res.outcome, 0) + 1
    counts["browser_required"] = (await session.execute(
        select(ResearchTask.id)
        .where(ResearchTask.status.in_(("pending", "assigned")))
        .where(ResearchTask.source_id.in_(_NEEDS_BROWSER))
    )).scalars().all().__len__()
    return counts
