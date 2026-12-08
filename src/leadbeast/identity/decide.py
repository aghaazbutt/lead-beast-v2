"""Decide step — merge, review, or separate (Dev Spec §11 step 4).

Thresholds live in config, tuned on the golden set.
Design favours missing a merge over making a bad one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from leadbeast.identity.compare import ComparisonResult

# Conservative defaults (Dev Spec §18 open decision 4)
MERGE_THRESHOLD = 0.85
REVIEW_THRESHOLD = 0.6

DecisionKind = Literal["merge", "review", "separate"]


@dataclass(frozen=True)
class Decision:
    kind: DecisionKind
    score: float
    reasons: list[str]


def decide(result: ComparisonResult) -> Decision:
    if result.score >= MERGE_THRESHOLD:
        return Decision(kind="merge", score=result.score, reasons=result.reasons)
    if result.score >= REVIEW_THRESHOLD:
        return Decision(kind="review", score=result.score, reasons=result.reasons)
    return Decision(kind="separate", score=result.score, reasons=result.reasons)
