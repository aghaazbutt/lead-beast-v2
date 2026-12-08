"""ICP pack module — YAML config + Pydantic validation.

Dev Spec §2 rule 2: packs are data, code never hardcodes a trade or a weight.
Feature Doc §3: a pack is a versioned file holding the offer, segment cells,
signals + weights, source order, playbook, policy profile, budget caps,
message templates.
"""

from leadbeast.packs.loader import load_pack
from leadbeast.packs.schema import (
    GateConfig,
    PackSpec,
    PressureSpec,
    ProblemSpec,
    SignalWeight,
)

__all__ = [
    "GateConfig",
    "PackSpec",
    "PressureSpec",
    "ProblemSpec",
    "SignalWeight",
    "load_pack",
]
