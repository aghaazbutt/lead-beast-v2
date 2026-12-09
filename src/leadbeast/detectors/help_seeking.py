"""help_seeking detector — Dev Spec §19.4.

Scans the business's homepage + a /services or /about page for help-seeking
phrases ("looking for", "can't keep up", "backed up", "waitlist", "accepting
new clients soon"). Finding one is a Timing lift (owner is signalling capacity
pressure). Absence = `observed_no`, never "no pressure".
"""

from __future__ import annotations

import re

import httpx

from leadbeast.core.config import get_settings
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


_HELP_PATTERNS = [
    r"\bnow hiring\b",
    r"\blooking for\b",
    r"\bjoin (?:our|the) team\b",
    r"\bwe(?:'| a)re hiring\b",
    r"\bcan'?t keep up\b",
    r"\bbacked up\b",
    r"\bwait[- ]?list\b",
    r"\baccepting new (?:clients|patients|customers) (?:soon|in)\b",
    r"\boverwhelmed\b",
    r"\bbooked (?:out|solid)\b",
    r"\bnext available\b",
]
_COMPILED = [re.compile(p, re.IGNORECASE) for p in _HELP_PATTERNS]


@detector
class HelpSeeking(Detector):
    name = "help_seeking"
    version = "1"
    produces = ("help_seeking",)
    needs_render = False
    cost_cents = 0
    window_days = 60

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        base = ctx.website or (f"https://{ctx.domain}" if ctx.domain else None)
        if not base:
            return DetectorResult(events=[self.unknown(ctx, "help_seeking", "no_url")])

        urls = [base] + [f"{base.rstrip('/')}/{p}" for p in ("services", "about", "careers")]

        found: list[tuple[str, str]] = []  # (phrase, url)
        try:
            async with httpx.AsyncClient(
                timeout=15.0,
                headers={"User-Agent": get_settings().user_agent},
                follow_redirects=True,
            ) as client:
                for u in urls:
                    try:
                        r = await client.get(u)
                        if r.status_code != 200:
                            continue
                        html = r.text
                    except httpx.HTTPError:
                        continue
                    # Strip scripts/styles to reduce false positives
                    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.DOTALL | re.IGNORECASE)
                    text = re.sub(r"<[^>]+>", " ", text)
                    for p, cre in zip(_HELP_PATTERNS, _COMPILED, strict=True):
                        m = cre.search(text)
                        if m:
                            found.append((m.group(0), u))
                    if found:
                        break
        except Exception as e:
            return DetectorResult(events=[self.unknown(ctx, "help_seeking", f"error:{e}")])

        if found:
            phrase, url = found[0]
            return DetectorResult(events=[self.ev(
                ctx, signal="help_seeking", state="observed_yes",
                source="http", source_url=url,
                value={"phrase": phrase, "matches": len(found)},
                span=phrase, confidence="medium",
            )])

        return DetectorResult(events=[self.ev(
            ctx, signal="help_seeking", state="observed_no",
            source="http", source_url=base,
        )])
