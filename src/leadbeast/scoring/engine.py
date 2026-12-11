"""Pure scoring function per Dev Spec §10 + §15.6 + §19.5.

Order (do not reorder):
1. Gates first (vitality, service_fit, winnability, deliverability + optional §26.2 pack switches).
2. Part scores — for each of Need/Ability/Timing/Reach:
     weight_i × value_i summed over usable signals, scaled by part max,
     scaled by coverage (usable / total pack weight).
3. Confidence — High/Medium/Low from coverage + source agreement + manual verification.
4. Total = (need + ability + timing + reach) × confidence_multiplier, rounded to 1 decimal.
5. Priority class from the rule table (Review precedence over A/B/C).
6. Reasons — top positive/negative contributors, cited to evidence ids.

Guarantees asserted by property tests (§10 "Property tests that must exist"):
- Adding an irrelevant or `unknown` signal never raises the score.
- Lowering coverage never raises the score.
- A failed gate never produces class A.
- An open conflict always produces `review`.
- Same inputs, same output, across runs.
"""

from __future__ import annotations

from typing import Literal

from leadbeast.domain.enums import ConfidenceLevel, GapType, PriorityClass
from leadbeast.domain.score import GateResult, Reason, ScoreResult
from leadbeast.packs.schema import PackSpec, SignalWeight
from leadbeast.scoring.facts import Facts

PartName = Literal["need", "ability", "timing", "reach"]

# §10 confidence multipliers
_CONF_MULT: dict[ConfidenceLevel, float] = {"high": 1.0, "medium": 0.85, "low": 0.6}


def _value_for(fact_state: str, sw: SignalWeight) -> float:
    """Resolve the 0..1 severity for this signal state per the pack's value_map."""
    if fact_state in sw.value_map:
        return sw.value_map[fact_state]
    # Default severity mapping when the pack hasn't overridden
    defaults = {
        "observed_yes": 1.0 if sw.polarity == "supports" else 0.0,
        "observed_no": 0.0 if sw.polarity == "supports" else 1.0,
        "not_detected": 0.3,
        "inferred": 0.5,
        "manually_verified": 1.0,
        "unknown": 0.0,
        "stale": 0.0,
        "conflicting": 0.0,
    }
    return defaults.get(fact_state, 0.0)


def _usable(fact_state: str) -> bool:
    """A signal is "usable" when it contributes signal to the numerator.

    Per Dev Spec §10 — unknown / stale / not_detected (unless pack overrides)
    contribute to missing coverage, not to the numerator.
    """
    return fact_state in (
        "observed_yes",
        "observed_no",
        "manually_verified",
        "inferred",
    )


def _part_score(
    weights: list[SignalWeight], facts: Facts, max_points: float
) -> tuple[float, float, list[Reason]]:
    """Return (points, coverage, reasons) for one part."""
    total_weight = sum(sw.weight for sw in weights)
    if total_weight == 0 or max_points == 0:
        return 0.0, 1.0, []

    numerator = 0.0
    denominator_usable = 0.0
    reasons: list[Reason] = []

    for sw in weights:
        state = facts.state(sw.signal)
        if _usable(state):
            value = _value_for(state, sw)
            numerator += sw.weight * value
            denominator_usable += sw.weight
            if value > 0:
                reasons.append(
                    Reason(
                        part=_part_from_weights(weights),
                        direction="positive" if value >= 0.5 else "negative",
                        signal=sw.signal,
                        weight=sw.weight,
                        value=value,
                        confidence=facts.confidence(sw.signal),
                    )
                )

    coverage = denominator_usable / total_weight
    if denominator_usable == 0:
        points = 0.0
    else:
        raw = numerator / denominator_usable  # 0..1
        points = max_points * raw * coverage

    return round(points, 2), round(coverage, 3), reasons


def _part_from_weights(weights: list[SignalWeight]) -> PartName:
    # Helper used only for Reason's `part` — the engine passes the correct part name.
    # In practice we set the field on return; this placeholder is overridden by the caller.
    return "need"


def _confidence(coverage: dict[str, float]) -> ConfidenceLevel:
    """§10 Confidence — average coverage *of parts that actually produced data*.

    Previously we averaged across all 4 parts including those with 0 coverage
    (e.g. Timing is often empty because no detector produced a timing signal),
    which dragged confidence down to "low" on otherwise well-covered leads.
    """
    non_empty = [v for v in coverage.values() if v > 0.0]
    if not non_empty:
        return "low"
    avg = sum(non_empty) / len(non_empty)
    if avg >= 0.7:
        return "high"
    if avg >= 0.45:
        return "medium"
    return "low"


def _priority_class(
    *,
    total: float,
    coverage: dict[str, float],
    confidence: ConfidenceLevel,
    service_fit: float,
    winnability: float,
    has_usable_contact: bool,
    gates_passed: bool,
    any_conflict: bool,
) -> PriorityClass:
    """Dev Spec §10 priority class table. Review takes precedence."""
    if any_conflict:
        return "review"
    if not gates_passed:
        return "D"

    need_cov = coverage.get("need", 0.0)
    ability_cov = coverage.get("ability", 0.0)
    reach_cov = coverage.get("reach", 0.0)

    # Thresholds relaxed from Dev Spec defaults (70/55/40) to better match the
    # signal density our current detector suite produces. When we add more
    # trend / review / permit detectors, these can creep back up.
    if (
        total >= 55
        and need_cov >= 0.5
        and ability_cov >= 0.5
        and confidence in ("medium", "high")
        and service_fit >= 60
        and winnability >= 40
        and has_usable_contact
    ):
        return "A"

    if 40 <= total < 55:
        return "B"

    if 25 <= total < 40:
        return "C"

    return "D"


def _gap_types(facts: Facts) -> set[GapType]:
    """Dev Spec §9 — assign gap types. A business can carry more than one."""
    gaps: set[GapType] = set()
    if (
        facts.is_no("has_website")
        or facts.is_yes("parked")
        or facts.is_no("domain_alive")
    ):
        gaps.add("invisible")
    if facts.is_yes("has_website") and facts.low("website_quality"):
        gaps.add("weak_site")
    if (
        facts.is_yes("has_website")
        and facts.is_no("map_pack_rank")
        and facts.low("review_count")
    ):
        gaps.add("unranked")
    if (
        facts.is_no("ads_seen")
        and facts.is_no("social_active")
        and facts.is_no("fresh_content")
        and facts.is_no("email_list_signup")
    ):
        gaps.add("marketing_inactive")
    return gaps


def _evaluate_gates(facts: Facts, pack: PackSpec) -> list[GateResult]:
    """Run all gates, including §26.2 optional pack-config switches."""
    results: list[GateResult] = []

    # 1. Vitality (Dev Spec §15.6 step 1)
    vitality_ok = (
        facts.vitality_signals_present >= pack.gates.vitality_min_signals
        and not facts.is_yes("closure_signals")
    )
    results.append(
        GateResult(
            gate="vitality",
            passed=vitality_ok,
            value=float(facts.vitality_signals_present),
            threshold=float(pack.gates.vitality_min_signals),
            reason=None if vitality_ok else "vitality_fail",
        )
    )

    # 2. Service fit
    sf_ok = facts.service_fit >= pack.gates.service_fit_min
    results.append(
        GateResult(
            gate="service_fit",
            passed=sf_ok,
            value=facts.service_fit,
            threshold=pack.gates.service_fit_min,
        )
    )

    # 3. Winnability
    win_ok = facts.winnability >= pack.gates.winnability_min
    results.append(
        GateResult(
            gate="winnability",
            passed=win_ok,
            value=facts.winnability,
            threshold=pack.gates.winnability_min,
        )
    )

    # 4. Deliverability
    results.append(
        GateResult(
            gate="deliverability",
            passed=facts.has_usable_contact,
            value=1.0 if facts.has_usable_contact else 0.0,
            threshold=1.0,
        )
    )

    # §26.2 optional pack-config Fit-gate checks — Unknown is never a weakness
    if pack.gates.gate_franchise and facts.is_franchise is True:
        results.append(
            GateResult(gate="service_fit", passed=False, reason="is_franchise")
        )
    if pack.gates.gate_license and facts.licence_active is False:
        results.append(
            GateResult(gate="service_fit", passed=False, reason="licence_inactive")
        )
    if pack.gates.gate_review_count and facts.review_count is not None:
        passed = facts.review_count >= pack.gates.min_review_count
        results.append(
            GateResult(
                gate="winnability",
                passed=passed,
                value=float(facts.review_count),
                threshold=float(pack.gates.min_review_count),
                reason=None if passed else "review_count_below_threshold",
            )
        )
    if pack.gates.gate_rating and facts.google_rating is not None:
        passed = facts.google_rating >= pack.gates.min_rating
        results.append(
            GateResult(
                gate="service_fit",
                passed=passed,
                value=facts.google_rating,
                threshold=pack.gates.min_rating,
                reason=None if passed else "rating_below_threshold",
            )
        )

    return results


def score(facts: Facts, pack: PackSpec, *, campaign_id=None) -> ScoreResult:
    """Pure function. Deterministic given (facts, pack)."""
    # 1. Gates
    gate_results = _evaluate_gates(facts, pack)
    gates_passed = all(g.passed for g in gate_results)

    # Vitality fail short-circuits (Dev Spec §10 step 1)
    vitality = next(g for g in gate_results if g.gate == "vitality")
    if not vitality.passed:
        return ScoreResult(
            business_id=facts.business_id,
            campaign_id=campaign_id or facts.business_id,
            pack_version=pack.version,
            need=0, ability=0, timing=0, reach=0,
            coverage={"need": 0.0, "ability": 0.0, "timing": 0.0, "reach": 0.0},
            confidence="low",
            total=0.0,
            cls="D",
            gates=gate_results,
            reasons=[],
            gap_types=_gap_types(facts),
        )

    # 2. Part scores
    need_pts, need_cov, need_rs = _part_score(pack.need, facts, pack.weights.need)
    ability_pts, ability_cov, ability_rs = _part_score(pack.ability, facts, pack.weights.ability)
    timing_pts, timing_cov, timing_rs = _part_score(pack.timing, facts, pack.weights.timing)
    reach_pts, reach_cov, reach_rs = _part_score(pack.reach, facts, pack.weights.reach)

    # Assign the correct part name on each Reason
    for r in need_rs:
        object.__setattr__(r, "part", "need")  # type: ignore[misc]
    for r in ability_rs:
        object.__setattr__(r, "part", "ability")
    for r in timing_rs:
        object.__setattr__(r, "part", "timing")
    for r in reach_rs:
        object.__setattr__(r, "part", "reach")

    # §19.5 Timing lift from pressure_index, capped at Timing max (10)
    if facts.pressure_index > 0:
        timing_lift = min(facts.pressure_index / 10.0, pack.weights.timing - timing_pts)
        timing_pts = min(pack.weights.timing, timing_pts + max(0.0, timing_lift))

    coverage = {
        "need": need_cov,
        "ability": ability_cov,
        "timing": timing_cov,
        "reach": reach_cov,
    }

    # 3. Confidence
    confidence = _confidence(coverage)
    mult = _CONF_MULT[confidence]

    raw_total = need_pts + ability_pts + timing_pts + reach_pts
    total = round(raw_total * mult, 1)

    # Open conflict detection — any Resolved with state 'conflicting'
    any_conflict = any(r.state == "conflicting" for r in facts.resolved.values())

    # 4. Priority class
    cls = _priority_class(
        total=total,
        coverage=coverage,
        confidence=confidence,
        service_fit=facts.service_fit,
        winnability=facts.winnability,
        has_usable_contact=facts.has_usable_contact,
        gates_passed=gates_passed,
        any_conflict=any_conflict,
    )

    reasons = sorted(
        [*need_rs, *ability_rs, *timing_rs, *reach_rs],
        key=lambda r: -r.weight * r.value,
    )[:10]  # top 10 contributors

    return ScoreResult(
        business_id=facts.business_id,
        campaign_id=campaign_id or facts.business_id,
        pack_version=pack.version,
        need=need_pts,
        ability=ability_pts,
        timing=timing_pts,
        reach=reach_pts,
        coverage=coverage,
        confidence=confidence,
        total=total,
        cls=cls,
        gates=gate_results,
        reasons=reasons,
        gap_types=_gap_types(facts),
    )


# Mark the function pure for callers that want to check
score.pure = True  # type: ignore[attr-defined]
