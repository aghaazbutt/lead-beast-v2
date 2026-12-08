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
        score += 0.5
        reasons.append("exact_domain")

    # Name fuzzy
    n_sim = _name_similarity(a.name, b.name)
    if n_sim > 0.85:
        score += 0.3 * n_sim
        reasons.append(f"name_{n_sim:.2f}")

    # Address + postcode
    if a.postcode and a.postcode == b.postcode:
        score += 0.1
        reasons.append("same_zip")
    a_sim = _address_similarity(a, b)
    if a_sim > 0.8:
        score += 0.1 * a_sim
        reasons.append(f"addr_{a_sim:.2f}")

    return ComparisonResult(score=min(1.0, score), reasons=reasons)
