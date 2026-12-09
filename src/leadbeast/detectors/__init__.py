"""M4 Detector SDK + built-in detectors.

Dev Spec §9 contract:
- A detector is a versioned module with name, produces, needs_render, cost_cents, window_days.
- It turns raw inputs into EvidenceEvents and does nothing else.
- It never scores, never decides a class, never sends.
- A detector may not call another detector — shared logic goes in helpers.
- A detector without recorded fixtures does not merge.
"""

# Side-effect imports — each module registers its detector with @detector when loaded.
from leadbeast.detectors import (  # noqa: F401 — side-effect imports
    geo_visibility,
    licence_registry,
    listing_claimed,
    local_rank,
    marketing_activity,
    marketing_stack,
    operating_style,
    review_activity,
    schema_presence,
    size_estimate,
    social_links,
    vitality,
    website_presence,
    website_quality,
)

# §30 agency readiness detectors
from leadbeast.detectors.agency import (  # noqa: F401
    analytics,
    blog_activity,
    branding,
    chatbot,
    ecommerce,
    email_capture,
    mobile_friendly,
    nap_consistency,
    platform_age,
    review_response,
    ssl_present,
)
from leadbeast.detectors.base import Detector, DetectorContext, DetectorResult
from leadbeast.detectors.registry import DETECTORS, detector, get_detector, list_detectors

__all__ = [
    "DETECTORS",
    "Detector",
    "DetectorContext",
    "DetectorResult",
    "detector",
    "get_detector",
    "list_detectors",
]

