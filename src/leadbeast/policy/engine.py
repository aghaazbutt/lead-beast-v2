"""Policy engine — approve / deny / review for every outbound or data action.

Dev Spec §13 rules table. Strict profile ships enforced; Standard / Custom
switchable by owner.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from leadbeast.domain.enums import PolicyDecision


@dataclass(frozen=True)
class PolicyContext:
    """Inputs the policy engine reads to decide."""

    action: Literal["draft", "send", "contact_lookup", "api_call"]
    business_id: UUID | None = None
    channel: str | None = None  # "email" | "phone" | "sms" | "whatsapp"
    draft_body: str | None = None
    cited_signal_precision: dict[str, float] = field(default_factory=dict)
    cited_signal_states: dict[str, str] = field(default_factory=dict)
    contact_email: str | None = None
    contact_phone_e164: str | None = None
    has_approval_row: bool = False
    mystery_check_done: bool = False
    priority_class: str | None = None  # from ScoreSnapshot.cls
    source_terms_ok: bool = True
    robots_ok: bool = True
    suppression_matches: list[str] = field(default_factory=list)
    daily_send_cap_remaining: int = 1000


@dataclass(frozen=True)
class Decision:
    """Policy engine output."""

    verdict: PolicyDecision
    reasons: list[str] = field(default_factory=list)


# Words banned from outreach drafts (Dev Spec §13 + §17.2).
_BANNED_WORDS: frozenset[str] = frozenset({
    "desperate", "failing", "struggling badly", "losing money",
    "going out of business", "on the verge", "insolvent",
})


def _check_banned_wording(body: str) -> list[str]:
    reasons: list[str] = []
    low = body.lower()
    for w in _BANNED_WORDS:
        if w in low:
            reasons.append(f"banned_word:{w}")
    return reasons


def _check_cited_precision(precisions: dict[str, float], min_pct: float = 0.9) -> list[str]:
    """A draft citing a signal below 90% golden precision is blocked."""
    reasons: list[str] = []
    for signal, p in precisions.items():
        if p < min_pct:
            reasons.append(f"signal_below_golden_precision:{signal}:{p:.2f}")
    return reasons


def _check_signal_states(states: dict[str, str]) -> list[str]:
    """Stale or conflicting cited signals block the draft."""
    reasons: list[str] = []
    for signal, state in states.items():
        if state in ("stale", "conflicting"):
            reasons.append(f"signal_state:{signal}:{state}")
    return reasons


def _check_suppression(matches: list[str]) -> list[str]:
    return [f"suppressed:{m}" for m in matches]


def hash_identifier(kind: str, value: str) -> str:
    """Deterministic hash for suppression lookups (never store raw PII hashes)."""
    return hashlib.sha256(f"{kind}:{value.strip().lower()}".encode()).hexdigest()


def check(ctx: PolicyContext) -> Decision:
    """Apply the Strict profile rules from Dev Spec §13."""
    reasons: list[str] = []

    # 1. Source terms + robots — always enforced.
    if not ctx.source_terms_ok:
        reasons.append("source_terms_violation")
    if not ctx.robots_ok:
        reasons.append("robots_txt_violation")

    # 2. Suppression list — always enforced.
    reasons.extend(_check_suppression(ctx.suppression_matches))

    # 3. Draft-specific checks
    if ctx.action == "draft":
        if ctx.draft_body:
            reasons.extend(_check_banned_wording(ctx.draft_body))
        reasons.extend(_check_cited_precision(ctx.cited_signal_precision))
        reasons.extend(_check_signal_states(ctx.cited_signal_states))

    # 4. Send-specific checks (nothing is sent in this ship, but the rules exist)
    if ctx.action == "send":
        if not ctx.has_approval_row:
            reasons.append("no_approval_row")
        if ctx.priority_class == "A" and not ctx.mystery_check_done:
            reasons.append("class_A_needs_mystery_check")
        if ctx.daily_send_cap_remaining <= 0:
            reasons.append("daily_cap_reached")

    # 5. Contact-finder paid-lookup gating
    if ctx.action == "contact_lookup" and ctx.priority_class not in ("A", "B", "review"):
        return Decision(verdict="deny", reasons=["paid_contact_lookup_class_restriction"])

    if any(r.startswith(("source_terms_violation", "robots_txt_violation", "suppressed:")) for r in reasons):
        return Decision(verdict="deny", reasons=reasons)
    if reasons:
        return Decision(verdict="needs_review" if ctx.action == "draft" else "deny", reasons=reasons)
    return Decision(verdict="allow", reasons=[])
