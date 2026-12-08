"""§30 Agency readiness signals — 14 signals that feed Need.

Signals 3, 4, 6, 7, 11, 12, 13, 14, 9 are free crawl-based detectors (built here).
Signals 2 and 10 are optional paid connectors (off by default, cost-guard-gated).
Signals 1, 5, 8 reuse existing detectors (fresh_content, review_activity, booking_widget).
"""

# Side-effect imports so the registry picks them up.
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
