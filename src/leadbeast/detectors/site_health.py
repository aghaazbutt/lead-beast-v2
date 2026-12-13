"""site_health detector — wires SSL Labs + PageSpeed + Wayback into the pipeline.

One detector, three signals: `ssl_grade`, `pagespeed_score`, `site_age_years`.
Produces inferred evidence with a cited source URL.

All three sources are free public APIs. Wayback is instant. SSL Labs is slow
(~60s for a fresh scan), so we only read cached results. PageSpeed is ~10-30s.
"""

from __future__ import annotations

from datetime import datetime, timezone

from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector
from leadbeast.sources.base import SourceQuery
from leadbeast.sources.pagespeed import PageSpeedSource
from leadbeast.sources.ssl_labs import SSLLabsSource
from leadbeast.sources.wayback import WaybackSource


@detector
class SiteHealth(Detector):
    name = "site_health"
    version = "1"
    produces = ("ssl_grade", "pagespeed_score", "site_age_years")
    needs_render = False
    cost_cents = 0
    window_days = 30

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        url = ctx.website or (f"https://{ctx.domain}" if ctx.domain else None)
        host = ctx.domain
        if not url or not host:
            return DetectorResult(events=[self.unknown(ctx, sig, "no_url") for sig in self.produces])

        events = []

        # SSL Labs — cached read, don't trigger a new scan
        try:
            async for rec in SSLLabsSource().fetch(SourceQuery(area=host)):
                grade = rec.payload.get("grade")
                if grade:
                    events.append(self.ev(
                        ctx, signal="ssl_grade",
                        state="inferred" if grade >= "C" else "observed_no",
                        value={"grade": grade},
                        source="ssl_labs",
                        source_url=f"https://www.ssllabs.com/ssltest/analyze.html?d={host}",
                        span=f"SSL Labs grade: {grade}",
                        confidence="high",
                    ))
                else:
                    events.append(self.ev(
                        ctx, signal="ssl_grade", state="unknown",
                        source="ssl_labs", source_url=url,
                        value={"reason": "no_cached_scan"},
                    ))
                break
            else:
                events.append(self.unknown(ctx, "ssl_grade", "ssl_labs_empty"))
        except Exception as e:
            events.append(self.unknown(ctx, "ssl_grade", f"ssl_labs:{e}"))

        # PageSpeed — mobile performance score (0..1 from Lighthouse)
        try:
            async for rec in PageSpeedSource().fetch(SourceQuery(area=url)):
                perf = rec.payload.get("performance_score")
                if perf is not None:
                    pct = int(round(float(perf) * 100))
                    state = (
                        "observed_yes" if pct >= 70
                        else "observed_no" if pct < 40
                        else "inferred"
                    )
                    events.append(self.ev(
                        ctx, signal="pagespeed_score",
                        state=state,
                        value={"score_percent": pct, "strategy": "mobile"},
                        source="pagespeed",
                        source_url=f"https://pagespeed.web.dev/report?url={url}",
                        span=f"PageSpeed mobile performance: {pct}/100",
                        confidence="high",
                    ))
                else:
                    events.append(self.unknown(ctx, "pagespeed_score", "no_score"))
                break
            else:
                events.append(self.unknown(ctx, "pagespeed_score", "pagespeed_empty"))
        except Exception as e:
            events.append(self.unknown(ctx, "pagespeed_score", f"pagespeed:{e}"))

        # Wayback — oldest snapshot → site age estimate
        try:
            async for rec in WaybackSource().fetch(SourceQuery(area=url)):
                ts = rec.payload.get("snapshot_timestamp")
                if ts and len(ts) >= 4:
                    try:
                        year = int(ts[:4])
                        age = datetime.now(timezone.utc).year - year
                        events.append(self.ev(
                            ctx, signal="site_age_years",
                            state="inferred",
                            value={"years": age, "first_seen_year": year},
                            source="wayback",
                            source_url=f"https://web.archive.org/web/{ts}/{url}",
                            span=f"First Wayback snapshot: {ts[:4]}",
                            confidence="medium",
                        ))
                    except ValueError:
                        events.append(self.unknown(ctx, "site_age_years", "bad_timestamp"))
                else:
                    events.append(self.unknown(ctx, "site_age_years", "no_snapshot"))
                break
            else:
                events.append(self.unknown(ctx, "site_age_years", "wayback_empty"))
        except Exception as e:
            events.append(self.unknown(ctx, "site_age_years", f"wayback:{e}"))

        return DetectorResult(events=events, cost_cents=0)
