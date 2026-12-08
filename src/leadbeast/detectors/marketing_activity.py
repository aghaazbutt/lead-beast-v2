"""marketing_activity detector — Dev Spec §9.

Composite: ads_seen, social_active, fresh_content, email_list_signup. These are
hard to detect without manual review of ad libraries + social profiles. Phase 2
emits `not_detected` when evidence is absent; manual sources create research
tasks in later phases.
"""

from __future__ import annotations

from leadbeast.detectors._html import detect_newsletter
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class MarketingActivity(Detector):
    name = "marketing_activity"
    version = "1"
    produces = ("ads_seen", "social_active", "fresh_content", "email_list_signup")
    needs_render = False
    cost_cents = 0
    window_days = 30

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        raw = ctx.raw
        html = raw.get("html")

        events = []

        # ads_seen — only observable from S33-S36 ad library research (manual).
        ads = raw.get("ads_seen")
        if ads is not None:
            events.append(self.ev(ctx, signal="ads_seen",
                                  state="observed_yes" if ads else "observed_no",
                                  source="ad_library_research"))
        else:
            events.append(self.ev(ctx, signal="ads_seen", state="not_detected", source="rule"))

        # social_active — manual review required (S14/S15/S16).
        social = raw.get("social_active")
        if social is not None:
            events.append(self.ev(ctx, signal="social_active",
                                  state="observed_yes" if social else "observed_no",
                                  source="manual"))
        else:
            events.append(self.ev(ctx, signal="social_active", state="not_detected", source="rule"))

        # fresh_content — HTML look for a dated blog / news section.
        if html:
            lowered = html.lower()
            has_blog = "/blog" in lowered or "news" in lowered or "<article" in lowered
            events.append(self.ev(ctx, signal="fresh_content",
                                  state="observed_yes" if has_blog else "observed_no",
                                  source="http"))
        else:
            events.append(self.ev(ctx, signal="fresh_content", state="not_detected", source="rule"))

        # email_list_signup — newsletter widget presence
        if html:
            had_newsletter = bool(detect_newsletter(html)) or any(
                m in html.lower() for m in ("newsletter", "subscribe", "sign up for")
            )
            events.append(self.ev(ctx, signal="email_list_signup",
                                  state="observed_yes" if had_newsletter else "observed_no",
                                  source="http"))
        else:
            events.append(self.ev(ctx, signal="email_list_signup", state="not_detected", source="rule"))

        return DetectorResult(events=events)
