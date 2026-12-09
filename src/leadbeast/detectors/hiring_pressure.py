"""hiring_pressure detector — Dev Spec §19.4.

Checks the business's own /careers or /jobs page for a current job post.
Hiring is a clue (not proof of marketing budget — it just means capacity is strained).

Automated: reads /careers, /jobs, /work-with-us.
Manual follow-up (Indeed, LinkedIn Jobs) creates research_tasks separately.
"""

from __future__ import annotations

import re

import httpx

from leadbeast.core.config import get_settings
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


_JOB_HINTS = [
    r"\bapply (?:now|today)\b",
    r"\bopen position",
    r"\bcurrent openings\b",
    r"\bjob (?:posting|opening)s?\b",
    r"\bfull[- ]?time\b",
    r"\bpart[- ]?time\b",
    r"\bwe(?:'| a)re hiring\b",
    r"\bjoin (?:our|the) team\b",
]
_RE = [re.compile(p, re.IGNORECASE) for p in _JOB_HINTS]


@detector
class HiringPressure(Detector):
    name = "hiring_pressure"
    version = "1"
    produces = ("hiring_pressure",)
    needs_render = False
    cost_cents = 0
    window_days = 60

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        base = ctx.website or (f"https://{ctx.domain}" if ctx.domain else None)
        if not base:
            return DetectorResult(events=[self.unknown(ctx, "hiring_pressure", "no_url")])

        paths = ["careers", "jobs", "join-us", "work-with-us", "join-our-team"]
        urls = [f"{base.rstrip('/')}/{p}" for p in paths]

        found: tuple[str, str] | None = None  # (phrase, url)
        checked_any = False
        try:
            async with httpx.AsyncClient(
                timeout=15.0,
                headers={"User-Agent": get_settings().user_agent},
                follow_redirects=True,
            ) as client:
                for u in urls:
                    try:
                        r = await client.get(u)
                    except httpx.HTTPError:
                        continue
                    if r.status_code != 200:
                        continue
                    checked_any = True
                    text = re.sub(r"<[^>]+>", " ", r.text)
                    for p, cre in zip(_JOB_HINTS, _RE, strict=True):
                        m = cre.search(text)
                        if m:
                            found = (m.group(0), str(r.url))
                            break
                    if found:
                        break
        except Exception as e:
            return DetectorResult(events=[self.unknown(ctx, "hiring_pressure", f"error:{e}")])

        if found:
            phrase, url = found
            return DetectorResult(events=[self.ev(
                ctx, signal="hiring_pressure", state="observed_yes",
                source="http", source_url=url, span=phrase,
                value={"phrase": phrase, "page": "careers"},
            )])
        if checked_any:
            return DetectorResult(events=[self.ev(
                ctx, signal="hiring_pressure", state="observed_no",
                source="http", source_url=base,
            )])
        return DetectorResult(events=[self.ev(
            ctx, signal="hiring_pressure", state="not_detected",
            source="http", source_url=base,
            value={"reason": "no_careers_page_found"},
        )])
