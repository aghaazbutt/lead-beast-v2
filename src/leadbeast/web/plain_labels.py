"""Plain-language labels for signals + gate names (Dev Spec §25.1).

Rule: never surface raw snake_case signal keys in the UI. This module is the
single source of truth; templates use `plain(name)` to render.
"""

from __future__ import annotations

_PLAIN_LABELS: dict[str, str] = {
    # Visibility / listing
    "has_website": "Has a website",
    "listing_claimed": "Map listing claimed",
    "map_pack_rank": "Map Pack visibility",
    "organic_rank": "Organic ranking",
    "geo_visibility": "Named in Google AI Overview",
    "schema_presence": "Structured data on site",

    # Site quality
    "https": "HTTPS / SSL",
    "ssl_present": "SSL / HTTPS",
    "mobile_friendly": "Mobile-friendly",
    "contact_path": "Contact info works",
    "booking_or_call_capture": "Booking or call capture",
    "load_time": "Page load speed",
    "email_capture_present": "Email capture",
    "chatbot_present": "Chatbot",
    "analytics_tracking_present": "Analytics tracking",
    "blog_activity_gap": "Blog / content activity",

    # Reviews + reputation
    "review_count": "Review count",
    "review_velocity": "Review velocity",
    "review_response_rate": "Owner review responses",
    "google_rating": "Google rating",
    "bbb_rating": "BBB rating",
    "yp_listing_complete": "Yellow Pages listing",

    # Social
    "social_presence": "Social presence",
    "fb_present": "Facebook",
    "ig_present": "Instagram",
    "li_present": "LinkedIn",
    "yt_present": "YouTube",
    "tiktok_present": "TikTok",
    "x_present": "X (Twitter)",
    "pinterest_present": "Pinterest",
    "yelp_present": "Yelp",
    "gbp_present": "Google Business Profile",

    # Vitality
    "open_status": "Currently open",
    "recent_activity": "Recent activity",
    "closure_signals": "Closure signals",
    "licence_active": "Licence active",

    # Sizing / operations
    "size_band": "Headcount",
    "size_source": "Headcount source",
    "operating_style": "Operating style",
    "is_franchise": "Franchise / chain",
    "nap_consistency": "Listing consistency (NAP)",
    "platform_age": "Website platform",

    # Marketing stack
    "cms": "CMS",
    "pixels": "Ad pixels installed",
    "chat_widget": "Chat widget",
    "booking_widget": "Booking widget",
    "email_platform": "Email platform",
    "ads_seen": "Ads seen",
    "ads_account_status": "Ad account status",
    "ecommerce_ready": "E-commerce ready",
    "branding_consistency": "Branding consistency",
    "backlink_strength": "Backlinks",

    # Timing / pressure
    "hiring_post": "Hiring post",
    "hiring_pressure": "Hiring / capacity pressure",
    "help_seeking": "Owner asking for help",
    "trend_review_pace": "Review pace trend",
    "urgent_help_post": "Urgent help post",
    "owner_change": "Owner change",
    "new_location": "New location",
    "permit_status": "Permit activity",
    "registry_events": "Registry events",

    # About-page extractor
    "owner_name": "Owner name",
    "owner_role": "Owner role",
    "years_in_business": "Years in business",
    "services_offered": "Services offered",
    "service_area_text": "Service area",
    "team_size_hint": "Team size hint",
}

_PLAIN_GATES: dict[str, str] = {
    "vitality": "Active & busy check",
    "service_fit": "Right fit for us",
    "winnability": "Likely to say yes",
    "deliverability": "Contact info works",
}


def plain(name: str) -> str:
    """Render a signal or gate key as human-readable label. Falls back to
    title-casing the raw key so unknown signals don't look broken."""
    if name in _PLAIN_LABELS:
        return _PLAIN_LABELS[name]
    if name in _PLAIN_GATES:
        return _PLAIN_GATES[name]
    return name.replace("_", " ").title()


def plain_state(state: str) -> str:
    """Pretty state name for templates."""
    return {
        "observed_yes": "Observed: Yes",
        "observed_no": "Observed: No",
        "not_detected": "Not detected",
        "unknown": "Unknown",
        "conflicting": "Conflicting",
        "inferred": "Inferred",
        "manually_verified": "Verified",
        "stale": "Stale",
    }.get(state, state.replace("_", " ").title())
