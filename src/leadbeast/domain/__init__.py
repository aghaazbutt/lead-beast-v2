"""Pure Pydantic domain models.

Dev Spec dependency rule: `domain` and `evidence` depend on nothing; everything
downstream depends on these.
"""

from leadbeast.domain.business import Business, Contact
from leadbeast.domain.campaign import Campaign, Offer
from leadbeast.domain.draft import ApprovalDecision, Outcome, OutreachDraft
from leadbeast.domain.enums import (
    AlertEvent,
    ConfidenceLevel,
    EvidenceState,
    GapType,
    LeadStatus,
    OperatingStyle,
    PriorityClass,
    ResearchOutcome,
    SizeBand,
    Trend,
)
from leadbeast.domain.evidence import EvidenceEvent, Resolved
from leadbeast.domain.score import GateResult, Reason, ScoreResult

__all__ = [
    "AlertEvent",
    "ApprovalDecision",
    "Business",
    "Campaign",
    "ConfidenceLevel",
    "Contact",
    "EvidenceEvent",
    "EvidenceState",
    "GapType",
    "GateResult",
    "LeadStatus",
    "Offer",
    "OperatingStyle",
    "Outcome",
    "OutreachDraft",
    "PriorityClass",
    "Reason",
    "ResearchOutcome",
    "Resolved",
    "ScoreResult",
    "SizeBand",
    "Trend",
]
