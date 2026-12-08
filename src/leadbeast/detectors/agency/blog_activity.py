"""blog_activity_gap — agency readiness §30, signal #4."""

from __future__ import annotations

import re
from datetime import datetime

import httpx

from leadbeast.core.clock import now
from leadbeast.core.config import get_settings
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector

_BLOG_RE = re.compile(r"/blog|/news|/articles|<article", re.IGNORECASE)
_DATE_RE = re.compile(r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})")


@detector
class BlogActivity(Detector):
    name = "blog_activity_gap"
    version = "1"
    produces = ("blog_activity_gap",)
    needs_render = False
    cost_cents = 0
    window_days = 90

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        url = ctx.website or (f"https://{ctx.domain}" if ctx.domain else None)
        if not url:
            return DetectorResult(events=[self.unknown(ctx, "blog_activity_gap", "no_url")])
        try:
            async with httpx.AsyncClient(
                timeout=15.0, headers={"User-Agent": get_settings().user_agent},
                follow_redirects=True,
            ) as client:
                resp = await client.get(url)
        except httpx.HTTPError as e:
            return DetectorResult(events=[self.unknown(ctx, "blog_activity_gap", f"http:{e}")])

        has_blog_link = bool(_BLOG_RE.search(resp.text))
        latest_date: datetime | None = None
        for yyyy, mm, dd in _DATE_RE.findall(resp.text):
            try:
                dt = datetime(int(yyyy), int(mm), int(dd))
                if latest_date is None or dt > latest_date:
                    latest_date = dt
            except ValueError:
                continue

        if not has_blog_link:
            state = "observed_yes"  # gap: no blog at all
            detail = "no_blog_section_detected"
        elif latest_date and (now().replace(tzinfo=None) - latest_date).days > 365:
            state = "observed_yes"
            detail = f"last_date_{latest_date.date().isoformat()}"
        else:
            state = "observed_no"
            detail = "recent_or_undetermined"

        return DetectorResult(events=[
            self.ev(ctx, signal="blog_activity_gap", state=state, source="http",
                    source_url=str(resp.url), value={"detail": detail})
        ])
