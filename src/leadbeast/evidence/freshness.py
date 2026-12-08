"""Default freshness windows per Dev Spec §6 and Feature Doc §15.3."""

from __future__ import annotations

from datetime import timedelta

DEFAULT_WINDOWS: dict[str, timedelta] = {
    # Website, listing, ads, social — 30 days (Feature Doc §15.3 / Dev Spec §6)
    "website_presence": timedelta(days=30),
    "website_quality": timedelta(days=90),  # site quality a bit longer per §15.3
    "listing_claimed": timedelta(days=30),
    "review_activity": timedelta(days=30),
    "marketing_activity": timedelta(days=30),
    "ads_presence": timedelta(days=14),  # §15.3 ad presence 14 days
    "social_activity": timedelta(days=30),
    # Search / rank — 30 days with three observations on separate days (§15.3)
    "local_rank": timedelta(days=30),
    # License and registry — 180 days
    "licence_registry": timedelta(days=180),
    "size_band": timedelta(days=180),
    "operating_style": timedelta(days=180),
    # Contact validity — 90 days
    "contact_email": timedelta(days=90),
    "contact_phone": timedelta(days=90),
    # Marketing stack, agency credits — 90 days
    "marketing_stack": timedelta(days=90),
    # Vitality — 30 days
    "vitality": timedelta(days=30),
    # Buying triggers — strength halves every 30 days (handled in pressure_index)
    "trigger": timedelta(days=60),
}


def freshness_for(signal: str) -> timedelta:
    """Return the freshness window for a signal, defaulting to 30 days."""
    return DEFAULT_WINDOWS.get(signal, timedelta(days=30))
