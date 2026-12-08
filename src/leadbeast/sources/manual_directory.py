"""Manual-directory adapter — the one adapter that handles ALL manual-only sources.

Dev Spec §5 + Agentic v1.1 §5 rule: manual-only sources (S01–S08, S13–S17,
S26–S27, S33–S36) must NEVER become a crawler. Instead this adapter emits a
`research_task` row with the exact source URL, step-by-step instructions, and
the evidence fields the researcher must fill in.

Covers 17 of the 47 sources without a single scrape.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord

# source_id → (human label, search URL template, "what to look for" instructions)
_MANUAL_SOURCES: dict[str, dict[str, str]] = {
    "S01": {
        "name": "Yellow Pages",
        "url": "https://www.yellowpages.com/search?search_terms={trade}&geo_location_terms={area}",
        "task": "Open the link, scan the first 10 listings, record name/phone/website.",
    },
    "S02": {
        "name": "Yelp",
        "url": "https://www.yelp.com/search?find_desc={trade}&find_loc={area}",
        "task": "Record star rating, review count, response rate to reviews.",
    },
    "S03": {
        "name": "Better Business Bureau",
        "url": "https://www.bbb.org/search?find_country=USA&find_loc={area}&find_text={trade}",
        "task": "Record BBB rating, accreditation, complaint count.",
    },
    "S04": {
        "name": "Chamber of Commerce",
        "url": "https://www.chamberofcommerce.com/business-directory",
        "task": "Note chamber membership status for each prospect.",
    },
    "S05": {
        "name": "Manta",
        "url": "https://www.manta.com/mb_52_ALL_{area}",
        "task": "Scan the directory and record any business not already in LeadBeast.",
    },
    "S06": {
        "name": "Angi",
        "url": "https://www.angi.com/companylist/us/{area}/{trade}.htm",
        "task": "Record Angi badges, review count, response rate.",
    },
    "S07": {
        "name": "Houzz Professionals",
        "url": "https://www.houzz.com/professionals/{trade}/{area}",
        "task": "Record project count, review count, response time.",
    },
    "S08": {
        "name": "Thumbtack",
        "url": "https://www.thumbtack.com/{trade}/{area}",
        "task": "Record response rate, review count.",
    },
    "S13": {
        "name": "LinkedIn Company Search",
        "url": "https://www.linkedin.com/search/results/companies/?keywords={trade}+{area}",
        "task": "Record size band, decision-maker name + role.",
    },
    "S14": {
        "name": "Facebook",
        "url": "https://www.facebook.com/search/pages/?q={trade}+{area}",
        "task": "Record last post date, follower count.",
    },
    "S15": {
        "name": "Instagram",
        "url": "https://www.instagram.com/explore/tags/{trade}/",
        "task": "Record last post date, posting cadence.",
    },
    "S16": {
        "name": "Reddit Search",
        "url": "https://www.reddit.com/search/?q={trade}+{area}",
        "task": "Note public complaints or recommendations.",
    },
    "S17": {
        "name": "Thomasnet",
        "url": "https://www.thomasnet.com/suppliers/usa/{trade}",
        "task": "Record supplier verification, categories served.",
    },
    "S26": {
        "name": "Indeed Jobs",
        "url": "https://www.indeed.com/jobs?q={trade}&l={area}",
        "task": "Record active job posts — hiring = growth or capacity gap.",
    },
    "S27": {
        "name": "LinkedIn Jobs",
        "url": "https://www.linkedin.com/jobs/search/?keywords={trade}&location={area}",
        "task": "Record hiring volume, roles, repost frequency.",
    },
    "S33": {
        "name": "Meta Ad Library",
        "url": "https://www.facebook.com/ads/library/?ad_type=all&country=US&q={name}",
        "task": "Record active ad count, ad creative types. Absence = Not observed, never No Ads.",
    },
    "S34": {
        "name": "Google Ads Transparency Center",
        "url": "https://adstransparency.google.com/?region=US&domain={domain}",
        "task": "Record advertiser status, ad count.",
    },
    "S35": {
        "name": "LinkedIn Ad Library",
        "url": "https://www.linkedin.com/ad-library/search?keyword={name}",
        "task": "Record B2B ad activity, targeting.",
    },
    "S36": {
        "name": "TikTok Top Ads",
        "url": "https://ads.tiktok.com/business/creativecenter/inspiration/topads/pc/en?period=30&region=US",
        "task": "Inspiration only. Record creative trends, not a complete advertiser list.",
    },
}


class ManualDirectoryAdapter(BaseSource):
    """Creates research_task rows for every manual-only source.

    Instead of scraping, yields a SourceRecord with payload={"research_task": {...}}.
    The caller writes the row to `research_task` for a human to complete.
    """

    name = "manual_directory"
    source_id = "manual_bundle"  # synthetic, not a real S-id
    cost_per_unit_cents = 0.0

    def __init__(self, *, manual_ids: list[str] | None = None) -> None:
        self._ids = manual_ids or sorted(_MANUAL_SOURCES.keys())

    async def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        area = query.area or "US"
        trade = query.trade or "local-services"
        for sid in self._ids:
            info = _MANUAL_SOURCES.get(sid)
            if not info:
                continue
            url = info["url"].format(area=area, trade=trade, name="", domain="")
            yield SourceRecord(
                source=sid,
                external_id=f"{sid}:{area}:{trade}",
                payload={
                    "research_task": {
                        "source_id": sid,
                        "source_name": info["name"],
                        "url": url,
                        "task_type": "discover_prospects",
                        "instruction": info["task"],
                        "area": area,
                        "trade": trade,
                    }
                },
            )


def known_manual_sources() -> dict[str, dict[str, str]]:
    """Expose the catalog so other modules can enumerate without a fetch call."""
    return dict(_MANUAL_SOURCES)
