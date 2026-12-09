"""Weighted compare within a block (Dev Spec §11 step 3)."""

from __future__ import annotations

from dataclasses import dataclass

from rapidfuzz import fuzz

from leadbeast.identity.normalize import Normalized


@dataclass(frozen=True)
class ComparisonResult:
    score: float  # 0.0 .. 1.0
    reasons: list[str]


def _name_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return float(fuzz.token_set_ratio(a, b)) / 100.0


def _address_similarity(a: Normalized, b: Normalized) -> float:
    if not a.street or not b.street:
        return 0.0
    return float(fuzz.token_set_ratio(a.street, b.street)) / 100.0


def compare(a: Normalized, b: Normalized) -> ComparisonResult:
    reasons: list[str] = []
    score = 0.0

    # Exact strong keys — a shared phone or domain is very strong evidence.
    phone_match = bool(a.phone_e164 and b.phone_e164 and a.phone_e164 == b.phone_e164)
    domain_match = bool(a.domain and b.domain and a.domain == b.domain)
    if phone_match:
        score += 0.6
        reasons.append("exact_phone")
    if domain_match:
        score += 0.6
        reasons.append("exact_domain")

    # Name similarity is the workhorse for Overpass + Google Places overlap
    # where neither record carries a phone or domain.
    n_sim = _name_similarity(a.name, b.name)
    if n_sim >= 0.95:
        score += 0.6
        reasons.append(f"name_exact_{n_sim:.2f}")
    elif n_sim >= 0.85:
        score += 0.35 * n_sim
        reasons.append(f"name_strong_{n_sim:.2f}")

    # Geographic agreement — strong when name already matched well.
    same_zip = bool(a.postcode and a.postcode == b.postcode)
    same_city = bool(a.city and b.city and a.city.lower() == b.city.lower())
    same_state = bool(a.state and b.state and a.state.lower() == b.state.lower())
    if same_zip:
        score += 0.15
        reasons.append("same_zip")
    elif same_city:
        score += 0.12
        reasons.append("same_city")
    elif same_state:
        score += 0.05
        reasons.append("same_state")

    a_sim = _address_similarity(a, b)
    if a_sim > 0.8:
        score += 0.15 * a_sim
        reasons.append(f"addr_{a_sim:.2f}")

    # Safety: exact name + anything geographic is a merge (0.9+) — Dev Spec
    # §11 says same-name-same-area must not stay as separate businesses.
    if n_sim >= 0.98 and (same_zip or same_city):
        score = max(score, 0.92)
        reasons.append("exact_name_same_area")

    return ComparisonResult(score=min(1.0, score), reasons=reasons)
