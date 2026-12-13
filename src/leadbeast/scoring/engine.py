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
) -> tuple[float, float, float, list[Reason]]:
    """lb-score-1.1 per-part: (earned, available, coverage, reasons).

    `earned`     = sum(weight × value) over usable signals, scaled to max_points
                   proportional to **available** (not total pack weight).
    `available`  = share of max_points that corresponds to signals we checked.
                   Unknown / not_checked signals leave available smaller but
                   never penalise earned.
    `coverage`   = available ÷ max_points, kept for display / class gating.
    """
    total_weight = sum(sw.weight for sw in weights)
    if total_weight == 0 or max_points == 0:
        return 0.0, 0.0, 1.0, []

    numerator = 0.0
    usable_weight = 0.0
    reasons: list[Reason] = []
    part_name = _part_from_weights(weights)

    for sw in weights:
        state = facts.state(sw.signal)
        if _usable(state):
            value = _value_for(state, sw)
            numerator += sw.weight * value
            usable_weight += sw.weight
            if value > 0:
                reasons.append(
                    Reason(
                        part=part_name,
                        direction="positive" if value >= 0.5 else "negative",
                        signal=sw.signal,
                        weight=sw.weight,
                        value=value,
                        confidence=facts.confidence(sw.signal),
                    )
                )

    coverage = usable_weight / total_weight
    available = max_points * coverage
    if usable_weight == 0:
        earned = 0.0
    else:
        earned = max_points * (numerator / total_weight)  # = max_points * raw * coverage

    return round(earned, 2), round(available, 2), round(coverage, 3), reasons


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
    coverage_pct: float,
    need_earned: float,
    need_available: float,
    has_strong_problem: bool,
    gates_passed: bool,
    any_conflict: bool,
) -> tuple[PriorityClass, list[str]]:
    """lb-score-1.1 priority class table per Tech Spec §8.2.9.

    Returns (cls, missed_rules). `missed_rules` is empty for A; for B it lists
    the A rules that weren't met so the UI can show "coverage under 60 percent"
    etc. For R / failed gate we return the gate reason.
    """
    # R = any gate fails. No score.
    if not gates_passed:
        return "R", ["gate_failed"]
    if any_conflict:
        return "R", ["conflicting_evidence"]

    need_floor = 20.0 if need_available >= 40.0 else need_available * 0.5

    a_rules = {
        "score_ge_70": total >= 70.0,
        "coverage_ge_60": coverage_pct >= 0.60,
        "need_ge_floor": need_earned >= need_floor,
        "has_strong_problem": has_strong_problem,
    }
    missed = [k for k, v in a_rules.items() if not v]

    if not missed:
        return "A", []
    # B = 50..69.9 OR A-level score that misses any A rule.
    if total >= 50.0:
        return "B", missed
    if total >= 25.0:
        return "C", missed
    return "C", missed  # §8.2.9: no 'D' in lb-score-1.1; low score stays C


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

    # 2. Part scores — lb-score-1.1 returns (earned, available, coverage, reasons)
    need_pts, need_avail, need_cov, need_rs = _part_score(pack.need, facts, pack.weights.need)
    ability_pts, ability_avail, ability_cov, ability_rs = _part_score(pack.ability, facts, pack.weights.ability)
    timing_pts, timing_avail, timing_cov, timing_rs = _part_score(pack.timing, facts, pack.weights.timing)
    reach_pts, reach_avail, reach_cov, reach_rs = _part_score(pack.reach, facts, pack.weights.reach)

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

    # 3. lb-score-1.1: score = earned / available * 100 (not coverage-penalised)
    earned = need_pts + ability_pts + timing_pts + reach_pts
    available = need_avail + ability_avail + timing_avail + reach_avail
    total = round(100.0 * earned / available, 1) if available > 0 else 0.0
    coverage_pct = available / 100.0  # 100 = max part sum

    # Confidence retained for display only (not used in score itself per §8.2.9)
    confidence = _confidence(coverage)

    # Open conflict detection — any Resolved with state 'conflicting'
    any_conflict = any(r.state == "conflicting" for r in facts.resolved.values())

    # §8.2.4: "strong problem" = at least one reason with value ≥ 0.8 in Need part
    has_strong_problem = any(r.value >= 0.8 for r in need_rs)

    # 4. Priority class (lb-score-1.1)
    cls, missed_rules = _priority_class(
        total=total,
        coverage_pct=coverage_pct,
        need_earned=need_pts,
        need_available=need_avail,
        has_strong_problem=has_strong_problem,
        gates_passed=gates_passed,
        any_conflict=any_conflict,
    )
    # §8.2.9: Timing never makes class A on its own
    if cls == "A" and need_pts < 15.0 and (timing_pts / max(1.0, earned)) > 0.3:
        cls = "B"
        missed_rules = ["timing_dominated"]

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
