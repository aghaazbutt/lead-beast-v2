"""nap_consistency — agency readiness §30, signal #9.

NAP = Name, Address, Phone. Across the business's directory listings they should
match. Reads from ctx.raw["directory_listings"] produced by other source adapters.
"""

from __future__ import annotations

from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


def _norm(s: str | None) -> str:
    return (s or "").strip().lower()


@detector
class NapConsistency(Detector):
    name = "nap_consistency"
    version = "1"
    produces = ("nap_consistency",)
    needs_render = False
    cost_cents = 0
    window_days = 180

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        listings = ctx.raw.get("directory_listings") or []
        if not isinstance(listings, list) or len(listings) < 2:
            return DetectorResult(events=[self.unknown(ctx, self.name, "fewer_than_two_listings")])

        mismatches = 0
        base = ctx.phone_e164, _norm(ctx.name)
        for lst in listings:
            phone = lst.get("phone_e164") if isinstance(lst, dict) else None
            name = lst.get("name") if isinstance(lst, dict) else None
            if phone and phone != base[0]:
                mismatches += 1
            if name and _norm(name) != base[1]:
                mismatches += 1

        gap = mismatches >= 1
        return DetectorResult(events=[
            self.ev(ctx, signal="nap_consistency",
                    state="observed_yes" if gap else "observed_no",
                    source="rule",
                    value={"mismatches": mismatches, "listings": len(listings)})
        ])
