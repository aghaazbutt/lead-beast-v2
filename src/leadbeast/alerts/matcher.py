"""WatchRule → MatchDecision matcher (Dev Spec §20.3).

Pure function: given a watch rule, a business snapshot, and the previous
pressure snapshot, decide whether an alert fires.

Dedupe key: `{business_id}:{aspect}:{event}:{cooldown_bucket}`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from leadbeast.domain.enums import AlertEvent


@dataclass(frozen=True)
class WatchRule:
    """One saved panic watch (persisted as panic_watch row)."""

    industries: list[str] = field(default_factory=list)   # pack keys; [] = any
    areas: list[str] = field(default_factory=list)         # "city, state" or ZIP; [] = any
    aspects: list[str] = field(default_factory=list)       # from Feature Doc §17.2
    problems: list[str] = field(default_factory=list)      # Problem Library ids
    technology: list[str] = field(default_factory=list)
    min_pressure: int = 60
    rising_only: bool = True
    min_class: Literal["A", "B", "review"] = "B"


@dataclass(frozen=True)
class BusinessState:
    """Subset of business + score + facts the matcher needs."""

    business_id: str
    trade: str | None
    area: str | None
    priority_class: Literal["A", "B", "C", "D", "review"] | None
    pressure_index: float
    pressure_direction: Literal["rising", "steady", "fading"]
    vitality_pass: bool
    can_pay: bool
    top_aspect: str | None
    problems_present: set[str] = field(default_factory=set)
    tech_present: set[str] = field(default_factory=set)
    unverified: bool = False


@dataclass(frozen=True)
class MatchDecision:
    matched: bool
    event: AlertEvent | None = None
    aspect: str | None = None
    unverified: bool = False
    reason: str = "ok"


_CLASS_RANK = {"A": 3, "B": 2, "review": 1, "C": 0, "D": 0}


def _in_scope(biz: BusinessState, rule: WatchRule) -> bool:
    if rule.industries and biz.trade not in rule.industries:
        return False
    if rule.areas and biz.area not in rule.areas:
        return False
    if rule.problems and not (set(rule.problems) & biz.problems_present):
        return False
    if rule.technology and not (set(rule.technology) & biz.tech_present):
        return False
    return True


def _class_ok(biz: BusinessState, rule: WatchRule) -> bool:
    if biz.priority_class is None:
        return False
    return _CLASS_RANK.get(biz.priority_class, 0) >= _CLASS_RANK[rule.min_class]


def _classify_event(
    *, prev_direction: str | None, prev_index: float | None, biz: BusinessState
) -> AlertEvent | None:
    """Return the event kind if the state transition triggers an alert."""
    if prev_direction is None:
        return "new_match"
    if biz.pressure_index - (prev_index or 0.0) >= 15:
        return "escalation"
    if prev_direction == "fading" and biz.pressure_direction == "rising":
        return "reopen"
    return None


def decide(
    *,
    biz: BusinessState,
    rule: WatchRule,
    prev_direction: str | None = None,
    prev_index: float | None = None,
) -> MatchDecision:
    """Apply a watch rule to a business snapshot."""
    # Hard gates — spec §20.3.
    if not biz.vitality_pass or not biz.can_pay:
        return MatchDecision(matched=False, reason="gate_fail")

    if not _in_scope(biz, rule):
        return MatchDecision(matched=False, reason="scope")

    if biz.pressure_index < rule.min_pressure:
        return MatchDecision(matched=False, reason="below_threshold")

    if rule.rising_only and biz.pressure_direction != "rising":
        return MatchDecision(matched=False, reason="not_rising")

    if not _class_ok(biz, rule):
        return MatchDecision(matched=False, reason="class")

    aspect = biz.top_aspect or (rule.aspects[0] if rule.aspects else None)
    if rule.aspects and aspect is None:
        return MatchDecision(matched=False, reason="aspect")
    if rule.aspects and aspect not in rule.aspects:
        return MatchDecision(matched=False, reason="aspect_mismatch")

    event = _classify_event(prev_direction=prev_direction, prev_index=prev_index, biz=biz)
    if event is None:
        return MatchDecision(matched=False, reason="no_change")

    return MatchDecision(
        matched=True,
        event=event,
        aspect=aspect,
        unverified=biz.unverified,
        reason="ok",
    )


def dedupe_key(*, business_id: str, aspect: str, event: AlertEvent, cooldown_bucket: int) -> str:
    return f"{business_id}:{aspect}:{event}:{cooldown_bucket}"
