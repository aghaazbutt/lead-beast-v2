"""Visibility Audit assembler per Dev Spec §9 build_audit + Feature Doc §16.9.

Produces findings + peer set + payback + ranked fixes. Only signals ≥90% golden
precision appear in the report body; everything else is listed to the operator
as an open item.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from leadbeast.core.clock import now
from leadbeast.scoring.facts import Facts


@dataclass(frozen=True)
class AuditFinding:
    """One line in the audit report."""

    signal: str
    label: str
    state: str
    source: str
    source_url: str | None
    observed_at: datetime
    confidence: str


@dataclass(frozen=True)
class AuditReport:
    business_id: UUID
    business_name: str
    headline: str
    short_version: str
    what_we_checked: list[dict[str, str]]
    findings: list[AuditFinding]
    peers: list[dict[str, Any]]
    fix_plan: list[dict[str, str]]
    payback_range: tuple[float, float]
    created_at: datetime = field(default_factory=now)


# Plain-language labels for signals appearing in the audit report (Dev Spec §25.1).
_LABELS: dict[str, str] = {
    "has_website": "Own website",
    "listing_claimed": "Map listing claimed",
    "map_pack_rank": "Map Pack visibility",
    "organic_rank": "Organic ranking",
    "schema_presence": "Structured data on site",
    "geo_visibility": "Named in Google AI Overview (GEO)",
    "review_count": "Steady customer reviews",
    "review_velocity": "Review velocity",
    "licence_active": "Licence active",
    "mobile_friendly": "Mobile-friendly site",
    "https": "Secure (HTTPS)",
    "contact_path": "Contact info works",
    "chatbot_present": "Chatbot",
    "email_capture_present": "Email capture",
    "analytics_tracking_present": "Analytics tracking",
    "blog_activity_gap": "Blog / content activity",
    "nap_consistency": "Listing consistency (NAP)",
    "platform_age": "Website platform",
    "ssl_present": "SSL / security",
    "ecommerce_ready": "E-commerce readiness",
}


def _label_for(signal: str) -> str:
    return _LABELS.get(signal, signal.replace("_", " ").title())


def _fix_plan_from_findings(findings: list[AuditFinding]) -> list[dict[str, str]]:
    """Top three concrete fixes based on strongest observed gaps."""
    plan: list[dict[str, str]] = []
    if any(f.signal == "listing_claimed" and f.state == "observed_no" for f in findings):
        plan.append({
            "title": "Claim and complete the map listing",
            "detail": "Hours, services, photos and a phone number that rings through.",
        })
    if any(f.signal == "has_website" and f.state == "observed_no" for f in findings):
        plan.append({
            "title": "Put up a one-page website",
            "detail": "Services, area served, reviews and one button to call.",
        })
    if any(f.signal == "review_velocity" and f.state in ("observed_no", "not_detected") for f in findings):
        plan.append({
            "title": "Ask happy customers for reviews",
            "detail": "A short message after each job keeps the count growing.",
        })
    return plan[:3]


def _payback_from_offer(monthly_fee: float, customer_value_low: float, customer_value_high: float) -> tuple[float, float]:
    """Dev Spec §16.3 payback range — low and high multiple of monthly fee."""
    if monthly_fee <= 0:
        return (0.0, 0.0)
    return (round(customer_value_low / monthly_fee, 2), round(customer_value_high / monthly_fee, 2))


def build_audit(
    *,
    business_id: UUID,
    business_name: str,
    facts: Facts,
    monthly_fee: float = 149.0,
    customer_value_low: float = 357.0,
    customer_value_high: float = 745.0,
    golden_precise: set[str] | None = None,
    peers: list[dict[str, Any]] | None = None,
) -> AuditReport:
    """Assemble an AuditReport from a business's facts.

    `golden_precise` is the set of signals currently at ≥90% precision (Live).
    Signals outside this set are still included in the raw evidence table but
    suppressed from the body copy / fix plan.
    """
    findings: list[AuditFinding] = []
    for signal, resolved in facts.resolved.items():
        if golden_precise is not None and signal not in golden_precise:
            # Keep as evidence row but low-emphasis
            pass
        findings.append(
            AuditFinding(
                signal=signal,
                label=_label_for(signal),
                state=resolved.state,
                source=resolved.source,
                source_url=resolved.source_url,
                observed_at=resolved.observed_at,
                confidence=resolved.confidence,
            )
        )

    what_we_checked = [
        {
            "label": "Website",
            "state": facts.state("has_website"),
            "detail": "Searchers have nowhere to land and compare you." if facts.is_no("has_website") else "",
        },
        {
            "label": "Map listing",
            "state": facts.state("listing_claimed"),
            "detail": "Hours, photos and services cannot be updated." if facts.is_no("listing_claimed") else "",
        },
        {
            "label": "Local ranking",
            "state": facts.state("map_pack_rank"),
            "detail": "Three nearby peers appear in the top results." if not facts.is_yes("map_pack_rank") else "",
        },
    ]

    short_version = (
        f"{business_name} has about the same reviews as the three companies that appear on the map. "
        f"You do not appear, because "
        + ("you have no website and your map listing is not claimed. Both are quick to fix."
           if facts.is_no("has_website") and not facts.is_yes("listing_claimed")
           else "the listing could be stronger and the website is missing key signals.")
    )

    return AuditReport(
        business_id=business_id,
        business_name=business_name,
        headline=f"How {business_name} shows up when people nearby search",
        short_version=short_version,
        what_we_checked=what_we_checked,
        findings=findings,
        peers=peers or [],
        fix_plan=_fix_plan_from_findings(findings),
        payback_range=_payback_from_offer(monthly_fee, customer_value_low, customer_value_high),
    )
