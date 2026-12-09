"""AlertCard — lock-screen-safe payload (Dev Spec §20.5)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from leadbeast.core.clock import now

# Neutral phrases ONLY — never distress wording in a lock-screen title.
_REASON_PHRASES: dict[str, str] = {
    "leads_leaking": "Time-sensitive: enquiries appear to have slowed",
    "delivery_stuck": "Time-sensitive: delivery appears to be stuck",
    "asking_for_help": "Time-sensitive: public request for help",
    "capacity_pressure": "Time-sensitive: hiring reposted",
    "technical_breakage": "Time-sensitive: site or domain issue",
    "reputation_shock": "Time-sensitive: sudden review change",
    "trigger_events": "Time-sensitive: new trigger event",
    "seasonal_squeeze": "Time-sensitive: seasonal window",
    "financial_strain": "Time-sensitive: financial strain signal",
    "demand_drop": "Time-sensitive: activity drop",
}


@dataclass(frozen=True)
class AlertCard:
    title: str
    line: str
    pressure: int
    direction: Literal["rising", "steady", "fading"]
    klass: str
    evidence_count: int
    confidence: Literal["high", "medium", "low"]
    detected_ago: str
    url: str
    actions: list[str] = field(default_factory=lambda: ["open", "draft", "snooze", "mute", "not_a_fit"])
    created_at: datetime = field(default_factory=now)


def build_card(
    *,
    business_name: str,
    trade: str | None,
    area: str | None,
    aspect: str,
    pressure: int,
    direction: str,
    klass: str,
    evidence_count: int,
    confidence: str,
    detected_at: datetime,
    url: str,
) -> AlertCard:
    """Compose the card. Title + line contain no contact details, no 'desperate'."""
    header = business_name
    if trade:
        header = f"{header} · {trade}"
    if area:
        header = f"{header} · {area}"
    line = _REASON_PHRASES.get(aspect, f"Time-sensitive: {aspect.replace('_', ' ')}")
    detected_ago = _humanize_ago(detected_at)
    return AlertCard(
        title=header[:80],
        line=line,
        pressure=pressure,
        direction=direction,  # type: ignore[arg-type]
        klass=klass,
        evidence_count=evidence_count,
        confidence=confidence,  # type: ignore[arg-type]
        detected_ago=detected_ago,
        url=url,
    )


def _humanize_ago(detected_at: datetime) -> str:
    delta = now() - detected_at
    seconds = int(delta.total_seconds())
    if seconds < 90:
        return f"{seconds}s ago"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"
