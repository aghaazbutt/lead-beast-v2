"""Trade/category vocabulary — maps human names to OSM filters.

Plain English trade name (what the operator picks in Campaign Studio) → list of
Overpass QL filters like `craft=hvac`. Keep this list in one place so the UI
pickers, the pipeline CLI, and the discovery module all agree.
"""

from __future__ import annotations

# Human label → list of OSM filters that should match it.
TRADE_FILTERS: dict[str, list[str]] = {
    # Home + building trades
    "hvac": ["craft=hvac", "craft=heating", "craft=air_conditioning"],
    "plumbing": ["craft=plumber", "shop=hardware"],
    "electrician": ["craft=electrician"],
    "roofing": ["craft=roofer"],
    "carpentry": ["craft=carpenter"],
    "painting": ["craft=painter"],
    "landscaping": ["craft=gardener", "shop=garden_centre"],
    "pest_control": ["craft=pest_control"],
    "general_contractor": ["craft=builder", "craft=stonemason"],
    # Automotive
    "auto_repair": ["shop=car_repair"],
    "tire_shop": ["shop=tyres"],
    "car_wash": ["amenity=car_wash"],
    # Food + beverage
    "restaurant": ["amenity=restaurant"],
    "cafe": ["amenity=cafe"],
    "bar": ["amenity=bar", "amenity=pub"],
    "bakery": ["shop=bakery"],
    "butcher": ["shop=butcher"],
    "pizzeria": ['amenity=restaurant"]["cuisine"~"pizza'],
    # Health + wellness
    "dentist": ["amenity=dentist"],
    "doctor": ["amenity=doctors"],
    "veterinary": ["amenity=veterinary"],
    "optician": ["shop=optician"],
    "pharmacy": ["amenity=pharmacy"],
    "chiropractor": ["healthcare=chiropractor"],
    # Personal services
    "hairdresser": ["shop=hairdresser"],
    "beauty": ["shop=beauty"],
    "nail_salon": ["shop=beauty", "shop=nails"],
    "massage": ["shop=massage"],
    # Professional services
    "accountant": ["office=accountant"],
    "lawyer": ["office=lawyer"],
    "insurance": ["office=insurance"],
    "real_estate": ["office=estate_agent"],
    "architect": ["office=architect"],
    "financial_advisor": ["office=financial"],
    # Retail
    "florist": ["shop=florist"],
    "pet_store": ["shop=pet"],
    "convenience": ["shop=convenience"],
    "liquor": ["shop=alcohol"],
    # Fitness
    "gym": ["leisure=fitness_centre", "sport=fitness"],
    "yoga": ["leisure=fitness_centre"],
    # Catch-alls so the operator can type anything
    "local_services": [
        "craft=hvac",
        "craft=plumber",
        "craft=electrician",
        "craft=carpenter",
        "craft=roofer",
        "shop=car_repair",
        "amenity=restaurant",
        "amenity=cafe",
        "shop=hairdresser",
    ],
}


def filters_for_trade(trade: str) -> list[str]:
    """Return the Overpass filter list for a trade name. Falls back gracefully."""
    key = trade.strip().lower().replace(" ", "_").replace("-", "_")
    if key in TRADE_FILTERS:
        return TRADE_FILTERS[key]
    # Last-resort: treat the word as a raw OSM tag value against craft/shop/amenity.
    return [f"craft={key}", f"shop={key}", f"amenity={key}"]


def known_trades() -> list[str]:
    return sorted(TRADE_FILTERS.keys())
