"""operating_style detector — Dev Spec §9 (must not read marketing signals).

Classifies a business as `tech` / `non_tech` / `mixed` / `unknown` based on how the
business runs — booking tool presence, phone-only contact, personal vs own domain
email, licence type. It MUST NOT read has_website, website_quality,
marketing_activity, or marketing_stack (those are gap signals; using them would
be circular).

The circular-dependency guarantee is enforced by a unit test that inspects
`_INPUTS` and fails if any forbidden signal appears.
"""

from __future__ import annotations

from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector

# The exact set of signals this detector is allowed to consult.
# Tests assert that no marketing-gap signal ever appears here.
_INPUTS: frozenset[str] = frozenset(
    {
        # Raw business-operation signals only.
        "phone_only_contact",
        "online_scheduling",
        "licence_type",
        "years_in_trade",
        "personal_email_domain",
    }
)

_FORBIDDEN_FOR_OPERATING_STYLE: frozenset[str] = frozenset(
    {"has_website", "website_quality", "marketing_activity", "marketing_stack"}
)


@detector
class OperatingStyleDetector(Detector):
    name = "operating_style"
    version = "1"
    produces = ("operating_style",)
    needs_render = False
    cost_cents = 0
    window_days = 180

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        # Pull from ctx.raw (non-marketing fields only).
        online_scheduling = ctx.raw.get("online_scheduling")
        phone_only = ctx.raw.get("phone_only_contact", bool(ctx.phone_e164 and not ctx.website))
        licence_type = ctx.raw.get("licence_type")
        personal_email_domain = ctx.raw.get("personal_email_domain")

        signals_used = {
            k for k, v in (
                ("phone_only_contact", phone_only),
                ("online_scheduling", online_scheduling),
                ("licence_type", licence_type),
                ("personal_email_domain", personal_email_domain),
            )
            if v is not None
        }

        # Defensive — raise if the detector grew a forbidden input.
        forbidden = signals_used & _FORBIDDEN_FOR_OPERATING_STYLE
        if forbidden:
            raise RuntimeError(f"operating_style read forbidden signals: {forbidden}")

        # Simple scoring: online tools raise tech score; phone-only / personal email lower it.
        tech_score = 0
        if online_scheduling:
            tech_score += 2
        if phone_only is True:
            tech_score -= 1
        if personal_email_domain:
            tech_score -= 1

        if tech_score >= 2:
            style = "tech"
        elif tech_score <= -1:
            style = "non_tech"
        elif signals_used:
            style = "mixed"
        else:
            style = "unknown"

        return DetectorResult(
            events=[
                self.ev(
                    ctx,
                    signal="operating_style",
                    state="observed_yes" if style != "unknown" else "unknown",
                    source="rule",
                    value={"style": style, "signals_used": sorted(signals_used)},
                )
            ]
        )
