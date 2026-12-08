"""Seed data for the 47-source registry (S01–S47) per info.md + Agentic v1.1 §5.

Loaded via `leadbeast seed` CLI. Every URL is authoritative and the access mode
determines whether an automated connector or a research task is created.
"""

from __future__ import annotations

from typing import Any

# access_mode: "automated" | "free_tier" | "manual" | "authorized_api" | "policy_reference" | "restricted"
SOURCES: list[dict[str, Any]] = [
    # 1. Local business + company discovery
    {"source_id": "S01", "name": "Yellow Pages", "base_url": "https://www.yellowpages.com/", "access_mode": "manual", "automation_allowed": False, "categories": ["local_directory"], "policy_notes": "Researcher task, not a scraper"},
    {"source_id": "S02", "name": "Yelp", "base_url": "https://www.yelp.com/search", "access_mode": "manual", "automation_allowed": False, "categories": ["local_directory", "reviews"]},
    {"source_id": "S03", "name": "Better Business Bureau", "base_url": "https://www.bbb.org/search", "access_mode": "manual", "automation_allowed": False, "categories": ["reputation"]},
    {"source_id": "S04", "name": "Chamber of Commerce", "base_url": "https://www.chamberofcommerce.com/", "access_mode": "manual", "automation_allowed": False, "categories": ["local_directory"]},
    {"source_id": "S05", "name": "Manta", "base_url": "https://www.manta.com/", "access_mode": "manual", "automation_allowed": False, "categories": ["sme_directory"]},
    {"source_id": "S06", "name": "Angi", "base_url": "https://www.angi.com/companylist/", "access_mode": "manual", "automation_allowed": False, "categories": ["trades"]},
    {"source_id": "S07", "name": "Houzz Professionals", "base_url": "https://www.houzz.com/professionals/", "access_mode": "manual", "automation_allowed": False, "categories": ["contractors"]},
    {"source_id": "S08", "name": "Thumbtack", "base_url": "https://www.thumbtack.com/", "access_mode": "manual", "automation_allowed": False, "categories": ["services"]},
    {"source_id": "S09", "name": "OpenStreetMap", "base_url": "https://www.openstreetmap.org/", "access_mode": "automated", "automation_allowed": True, "categories": ["geospatial"], "policy_notes": "ODbL — attribution required"},
    {"source_id": "S10", "name": "Overpass Turbo", "base_url": "https://overpass-api.de/api/interpreter", "access_mode": "automated", "automation_allowed": True, "categories": ["geospatial"]},
    {"source_id": "S11", "name": "Google Search", "base_url": "https://www.google.com/", "access_mode": "manual", "automation_allowed": False, "categories": ["search"]},
    {"source_id": "S12", "name": "Google Maps", "base_url": "https://www.google.com/maps", "access_mode": "restricted", "automation_allowed": False, "policy_notes": "Not a lead source — GBP policy reference only"},
    {"source_id": "S13", "name": "LinkedIn Company Search", "base_url": "https://www.linkedin.com/search/results/companies/", "access_mode": "manual", "automation_allowed": False, "categories": ["professional"]},
    {"source_id": "S14", "name": "Facebook", "base_url": "https://www.facebook.com/", "access_mode": "manual", "automation_allowed": False, "categories": ["social"]},
    {"source_id": "S15", "name": "Instagram", "base_url": "https://www.instagram.com/", "access_mode": "manual", "automation_allowed": False, "categories": ["social"]},
    {"source_id": "S16", "name": "Reddit Search", "base_url": "https://www.reddit.com/search/", "access_mode": "manual", "automation_allowed": False, "categories": ["community"]},
    {"source_id": "S17", "name": "Thomasnet", "base_url": "https://www.thomasnet.com/suppliers", "access_mode": "manual", "automation_allowed": False, "categories": ["b2b", "industrial"]},
    # 2. US government + official intelligence
    {"source_id": "S18", "name": "SBA Small Business Search", "base_url": "https://search.certifications.sba.gov/", "access_mode": "automated", "automation_allowed": True, "categories": ["government"]},
    {"source_id": "S19", "name": "SAM.gov Entity Information", "base_url": "https://sam.gov/entity-information", "access_mode": "authorized_api", "automation_allowed": True, "categories": ["federal_vendor"]},
    {"source_id": "S20", "name": "SAM.gov Contract Opportunities", "base_url": "https://sam.gov/opportunities", "access_mode": "automated", "automation_allowed": True, "categories": ["federal_procurement"]},
    {"source_id": "S21", "name": "USAspending.gov", "base_url": "https://www.usaspending.gov/search", "access_mode": "automated", "automation_allowed": True, "categories": ["federal_awards"]},
    {"source_id": "S22", "name": "SEC EDGAR", "base_url": "https://www.sec.gov/edgar/search/", "access_mode": "automated", "automation_allowed": True, "categories": ["public_companies"]},
    {"source_id": "S23", "name": "NASS Corporate Registration Directory", "base_url": "https://www.nass.org/business-services/corporate-registration", "access_mode": "automated", "automation_allowed": True, "categories": ["state_registry"]},
    {"source_id": "S24", "name": "SBA State Registration Lookup", "base_url": "https://www.sba.gov/counseling/launch-your-business/state-registration-lookup/", "access_mode": "automated", "automation_allowed": True, "categories": ["state_registry"]},
    {"source_id": "S25", "name": "US Census County Business Patterns", "base_url": "https://www.census.gov/programs-surveys/cbp/data/datasets.html", "access_mode": "automated", "automation_allowed": True, "categories": ["demographics"]},
    # 3. Hiring + intent signals
    {"source_id": "S26", "name": "Indeed", "base_url": "https://www.indeed.com/", "access_mode": "manual", "automation_allowed": False, "categories": ["jobs"]},
    {"source_id": "S27", "name": "LinkedIn Jobs", "base_url": "https://www.linkedin.com/jobs/", "access_mode": "manual", "automation_allowed": False, "categories": ["jobs"]},
    {"source_id": "S28", "name": "Google Alerts", "base_url": "https://www.google.com/alerts", "access_mode": "automated", "automation_allowed": True, "categories": ["news"]},
    {"source_id": "S29", "name": "Google Trends", "base_url": "https://trends.google.com/trends/", "access_mode": "automated", "automation_allowed": True, "categories": ["demand"]},
    {"source_id": "S30", "name": "Google News", "base_url": "https://news.google.com/", "access_mode": "automated", "automation_allowed": True, "categories": ["news"]},
    {"source_id": "S31", "name": "Eventbrite", "base_url": "https://www.eventbrite.com/", "access_mode": "automated", "automation_allowed": True, "categories": ["events"]},
    {"source_id": "S32", "name": "Meetup", "base_url": "https://www.meetup.com/find/", "access_mode": "automated", "automation_allowed": True, "categories": ["community"]},
    # 4. Advertising intelligence
    {"source_id": "S33", "name": "Meta Ad Library", "base_url": "https://www.facebook.com/ads/library/", "access_mode": "manual", "automation_allowed": False, "categories": ["ads"]},
    {"source_id": "S34", "name": "Google Ads Transparency Center", "base_url": "https://adstransparency.google.com/", "access_mode": "manual", "automation_allowed": False, "categories": ["ads"]},
    {"source_id": "S35", "name": "LinkedIn Ad Library", "base_url": "https://www.linkedin.com/ad-library/", "access_mode": "manual", "automation_allowed": False, "categories": ["ads", "b2b"]},
    {"source_id": "S36", "name": "TikTok Top Ads", "base_url": "https://ads.tiktok.com/business/creativecenter/inspiration/topads/pc/en", "access_mode": "manual", "automation_allowed": False, "categories": ["ads", "research"]},
    # 5. Website + technical intelligence
    {"source_id": "S37", "name": "Google PageSpeed Insights", "base_url": "https://pagespeed.web.dev/", "access_mode": "automated", "automation_allowed": True, "categories": ["website"]},
    {"source_id": "S38", "name": "Chrome Lighthouse", "base_url": "https://developer.chrome.com/docs/lighthouse/overview/", "access_mode": "automated", "automation_allowed": True, "categories": ["website"]},
    {"source_id": "S39", "name": "Qualys SSL Labs", "base_url": "https://www.ssllabs.com/ssltest/", "access_mode": "automated", "automation_allowed": True, "categories": ["website"]},
    {"source_id": "S40", "name": "crt.sh", "base_url": "https://crt.sh/", "access_mode": "automated", "automation_allowed": True, "categories": ["domain", "cert"]},
    {"source_id": "S41", "name": "Wayback Machine", "base_url": "https://web.archive.org/", "access_mode": "automated", "automation_allowed": True, "categories": ["history"]},
    {"source_id": "S42", "name": "Official company website discovery", "base_url": "https://www.google.com/search", "access_mode": "automated", "automation_allowed": True, "categories": ["company_site"]},
    {"source_id": "S43", "name": "USA.gov State Governments", "base_url": "https://www.usa.gov/state-governments", "access_mode": "automated", "automation_allowed": True, "categories": ["government", "state"]},
    {"source_id": "S44", "name": "USA.gov Local Governments", "base_url": "https://www.usa.gov/local-governments", "access_mode": "automated", "automation_allowed": True, "categories": ["government", "local"]},
    # 6. Client-authorized integrations + policy reference
    {"source_id": "S45", "name": "Google Search Console", "base_url": "https://search.google.com/search-console/", "access_mode": "authorized_api", "automation_allowed": True, "auth_type": "oauth2", "policy_notes": "Post-sale, client authorization required"},
    {"source_id": "S46", "name": "Google Business Profile APIs", "base_url": "https://developers.google.com/my-business/content/overview", "access_mode": "authorized_api", "automation_allowed": True, "auth_type": "oauth2", "policy_notes": "Post-sale, client authorization required"},
    {"source_id": "S47", "name": "Google Maps Platform Places Policy", "base_url": "https://developers.google.com/maps/documentation/places/web-service/policies", "access_mode": "policy_reference", "automation_allowed": False, "policy_notes": "Compliance reference only — Google Maps/Places data must NEVER be stored in LeadBeast"},
]


def seed_source_registry() -> list[dict[str, Any]]:
    """Return the full S01–S47 registry rows ready for insert."""
    return SOURCES
