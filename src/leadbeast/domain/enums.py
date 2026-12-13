"""Enum Literals used across the domain.

Values exactly match Dev Spec §5 DDL + §9 + §15 definitions.
"""

from __future__ import annotations

from typing import Literal

# §5 evidence_event.state — CHECK constraint enforces this
EvidenceState = Literal[
    "observed_yes",
    "observed_no",
    "not_detected",
    "unknown",
    "conflicting",
    "inferred",
    "manually_verified",
    "stale",
]

# §10 confidence multipliers (High 1.0, Medium 0.7, Low 0.4)
ConfidenceLevel = Literal["high", "medium", "low"]

# §9 gap types — Section 15.6 labels
GapType = Literal["invisible", "weak_site", "unranked", "marketing_inactive"]

# lb-score-1.1 priority classes per Tech Spec §8.2.9.
# R = any gate failed, no score. D and 'review' kept for legacy rows.
PriorityClass = Literal["A", "B", "C", "D", "R", "review"]

# Business lifecycle status (also shown on Business 360 per §9)
LeadStatus = Literal["ready", "needs_review", "suppressed"]

# Operating style — read only from non-marketing signals (§9 operating_style)
OperatingStyle = Literal["tech", "non_tech", "mixed", "unknown"]

# Size bands (M3 — §9 size_estimate output)
SizeBand = Literal["1_to_5", "6_to_25", "26_to_150", "151_plus", "unknown"]

# Research queue outcome (Agentic doc §7, Dev Spec §19 research_tasks)
ResearchOutcome = Literal[
    "verified",
    "estimated",
    "not_observed",
    "unknown",
    "requires_client_authorization",
    "restricted_do_not_store",
]

# §24.4 trend direction
Trend = Literal["improving", "stable", "declining", "unknown"]

# §20 Panic Alert events (dedupe key component)
AlertEvent = Literal["new_match", "escalation", "new_trigger", "reopen"]

# §19.2 problem kinds
ProblemKind = Literal["structural", "acute"]

# §19.7 pressure direction (feeds hot ordering)
PressureDirection = Literal["rising", "steady", "fading"]

# §13 policy engine decision
PolicyDecision = Literal["allow", "deny", "needs_review"]

# §5 outreach_draft.status — never moves to "sent" in this ship
DraftStatus = Literal["draft", "approved", "rejected", "sent"]
