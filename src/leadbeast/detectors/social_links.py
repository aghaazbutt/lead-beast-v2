"""social_links detector — scans the business website for social profile links.

Looks for Facebook / Instagram / LinkedIn / YouTube / TikTok / X / Pinterest
profile URLs embedded in the HTML. Produces evidence per platform plus an
aggregate `social_presence` signal. Does NOT scrape the social platforms
themselves (that's spec-restricted manual-only).
"""

from __future__ import annotations

import re

import httpx

from leadbeast.core.config import get_settings
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector

_PATTERNS: dict[str, re.Pattern[str]] = {
    "facebook": re.compile(r'https?://(?:www\.)?facebook\.com/([A-Za-z0-9._\-/]+)', re.IGNORECASE),
    "instagram": re.compile(r'https?://(?:www\.)?instagram\.com/([A-Za-z0-9._\-/]+)', re.IGNORECASE),
    "linkedin": re.compile(r'https?://(?:www\.)?linkedin\.com/(?:company|in|pub)/([A-Za-z0-9._\-/]+)', re.IGNORECASE),
    "youtube": re.compile(r'https?://(?:www\.)?youtube\.com/(?:c|channel|user|@)([A-Za-z0-9._\-/]+)', re.IGNORECASE),
    "tiktok": re.compile(r'https?://(?:www\.)?tiktok\.com/(@[A-Za-z0-9._\-]+)', re.IGNORECASE),
    "twitter": re.compile(r'https?://(?:www\.)?(?:twitter|x)\.com/([A-Za-z0-9._\-]+)', re.IGNORECASE),
    "pinterest": re.compile(r'https?://(?:www\.)?pinterest\.com/([A-Za-z0-9._\-/]+)', re.IGNORECASE),
    "yelp": re.compile(r'https?://(?:www\.)?yelp\.com/biz/([A-Za-z0-9._\-]+)', re.IGNORECASE),
    "gbp": re.compile(r'https?://(?:www\.)?g\.page/([A-Za-z0-9._\-]+)', re.IGNORECASE),
}


@detector
class SocialLinks(Detector):
    name = "social_links"
    version = "1"
    produces = (
        "social_presence",
        "fb_present", "ig_present", "li_present", "yt_present",
        "tt_present", "tw_present", "pin_present", "yelp_present", "gbp_present",
    )
    needs_render = False
    cost_cents = 0
    window_days = 60

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        url = ctx.website or (f"https://{ctx.domain}" if ctx.domain else None)
        if not url:
            return DetectorResult(events=[self.unknown(ctx, "social_presence", "no_url")])

        try:
            async with httpx.AsyncClient(
                timeout=15.0,
                headers={"User-Agent": get_settings().user_agent},
                follow_redirects=True,
            ) as client:
                resp = await client.get(url)
        except httpx.HTTPError as e:
            for sig in self.produces:
                return DetectorResult(events=[self.unknown(ctx, "social_presence", f"http:{e}")])

        html = resp.text
        found: dict[str, list[str]] = {}
        for platform, pattern in _PATTERNS.items():
            matches = pattern.findall(html)
            if matches:
                # Dedupe and drop paths that look like share buttons (short handles only)
                clean = sorted({m.strip("/") for m in matches if m and not m.startswith("sharer")})
                if clean:
                    found[platform] = clean[:3]

        signal_map = {
            "facebook": "fb_present", "instagram": "ig_present", "linkedin": "li_present",
            "youtube": "yt_present", "tiktok": "tt_present", "twitter": "tw_present",
            "pinterest": "pin_present", "yelp": "yelp_present", "gbp": "gbp_present",
        }
        events = []
        for platform, signal in signal_map.items():
            if platform in found:
                events.append(self.ev(
                    ctx, signal=signal, state="observed_yes", source="http",
                    source_url=str(resp.url),
                    value={"handles": found[platform]},
                ))
            else:
                events.append(self.ev(
                    ctx, signal=signal, state="observed_no", source="http",
                    source_url=str(resp.url),
                ))

        # Aggregate signal: observed_yes if ≥2 platforms present; observed_no if 0; inferred if 1.
        count = len(found)
        if count >= 2:
            state = "observed_yes"
        elif count == 1:
            state = "inferred"
            span = next(iter(found.values()))[0][:200]
        else:
            state = "observed_no"

        if state == "inferred":
            events.append(self.ev(
                ctx, signal="social_presence", state="inferred", source="http",
                source_url=str(resp.url), span=span,
                value={"platforms_found": sorted(found.keys()), "count": count},
            ))
        else:
            events.append(self.ev(
                ctx, signal="social_presence", state=state, source="http",
                source_url=str(resp.url),
                value={"platforms_found": sorted(found.keys()), "count": count},
            ))

        return DetectorResult(events=events)
