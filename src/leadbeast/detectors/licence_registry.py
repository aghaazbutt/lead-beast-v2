"""licence_registry detector — Dev Spec §9.

Reads licence status from state-registry payload (ctx.raw). Not a crawler —
the state-registry source adapter (S23/S24) feeds data in.
"""

from __future__ import annotations

from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import detector


@detector
class LicenceRegistry(Detector):
    name = "licence_registry"
    version = "1"
    produces = ("licence_active", "licence_type", "issued_date")
    needs_render = False
    cost_cents = 0
    window_days = 180

    async def run(self, ctx: DetectorContext) -> DetectorResult:
        raw = ctx.raw.get("licence", {}) if isinstance(ctx.raw.get("licence"), dict) else {}

        events = []
        active = raw.get("active")
        if isinstance(active, bool):
            events.append(self.ev(ctx, signal="licence_active",
                                  state="observed_yes" if active else "observed_no",
                                  source=raw.get("source", "state_registry"),
                                  source_url=raw.get("url"),
                                  value={"licence_id": raw.get("licence_id")}))
        else:
            events.append(self.unknown(ctx, "licence_active", "no_registry_data"))

        ltype = raw.get("type")
        if ltype:
            events.append(self.ev(ctx, signal="licence_type", state="observed_yes",
                                  source="state_registry", value={"type": ltype}))
        else:
            events.append(self.ev(ctx, signal="licence_type", state="not_detected", source="rule"))

        issued = raw.get("issued_date")
        if issued:
            events.append(self.ev(ctx, signal="issued_date", state="observed_yes",
                                  source="state_registry", value={"issued_date": issued}))
        else:
            events.append(self.ev(ctx, signal="issued_date", state="not_detected", source="rule"))

        return DetectorResult(events=events)
