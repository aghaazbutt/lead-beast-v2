"""Draft generator + lint.

Dev Spec §8 M8 + §13 draft-time policy — produce an OutreachDraft that cites
evidence ids, run `policy.check` with precision + state data, return allow/deny.

The LLM is optional — the deterministic template works without any model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from jinja2 import Template

from leadbeast.core.clock import now
from leadbeast.core.ids import new_id
from leadbeast.domain.business import Business, Contact
from leadbeast.domain.draft import OutreachDraft
from leadbeast.domain.evidence import Resolved
from leadbeast.domain.score import ScoreResult
from leadbeast.policy.engine import Decision, PolicyContext, check


@dataclass
class DraftResult:
    draft: OutreachDraft | None
    decision: Decision
    cited_signals: list[str] = field(default_factory=list)


_OPENER_TEMPLATE = Template(
    """Hi{% if contact_name %} {{ contact_name }}{% endif %},

I looked at how {{ business.canonical_name }} shows up when people nearby search for {{ trade_label }}.
{% if gap_line %}{{ gap_line }}{% endif %}
{% if peer_line %}{{ peer_line }}{% endif %}
Would it be useful if I sent over a one-page summary of what I found? No cost, and if it's not useful you can just tell me so.

— {{ operator_name }}""",
    autoescape=False,
)


_CONFIRMED_PROBE_SOURCES = {"web_search", "http_check", "probe", "pagespeed", "chrome"}


def _gap_line_from_facts(resolved: dict[str, Resolved]) -> str:
    """Pick one evidence-cited observation to lead with.

    Only make a definitive claim ("no website", "listing not claimed") when the
    supporting evidence came from an actual probe — not from the empty-domain
    early-exit in WebsitePresence or the empty-source-record branch in
    listing_claimed. Otherwise we open every outreach with a demonstrably
    wrong statement about prospects who clearly have a website / claimed
    listing in reality, and the operator loses trust in the first sentence.
    """
    has_site = resolved.get("has_website")
    listing = resolved.get("listing_claimed")
    if (
        has_site
        and has_site.state == "observed_no"
        and has_site.source in _CONFIRMED_PROBE_SOURCES
    ):
        return "There's no website I can find, which means searchers have nowhere to land."
    if (
        listing
        and listing.state == "observed_no"
        and listing.source in _CONFIRMED_PROBE_SOURCES
    ):
        return "Your map listing isn't claimed, so hours and services can't be updated."
    rank = resolved.get("map_pack_rank")
    if (
        rank
        and rank.state == "observed_no"
        and rank.source in _CONFIRMED_PROBE_SOURCES
    ):
        return "You're not in the Map Pack for your service and town."
    return ""


def _collect_cited_ids(resolved: dict[str, Resolved]) -> tuple[list[UUID], list[str]]:
    """Return (evidence_ids, signal_names) for the signals we cited."""
    ids: list[UUID] = []
    names: list[str] = []
    for signal in ("has_website", "listing_claimed", "map_pack_rank"):
        r = resolved.get(signal)
        if r is not None and r.state in ("observed_no", "not_detected"):
            names.append(signal)
    return ids, names  # IDs filled when pipeline persists; empty is fine for draft body
    # Note: the pipeline attaches actual evidence IDs when saving.


def draft_opener(
    *,
    business: Business,
    resolved: dict[str, Resolved],
    score: ScoreResult,
    contact: Contact | None,
    operator_name: str,
    campaign_id: UUID,
    trade_label: str | None = None,
    golden_precisions: dict[str, float] | None = None,
) -> DraftResult:
    """Build a draft opener. Returns (draft, decision). Policy decides whether it can proceed."""
    gap_line = _gap_line_from_facts(resolved)
    _, cited_names = _collect_cited_ids(resolved)

    body = _OPENER_TEMPLATE.render(
        business=business,
        contact_name=contact.name.split()[0] if contact and contact.name else None,
        trade_label=trade_label or (business.trade or "your trade"),
        gap_line=gap_line,
        peer_line="",
        operator_name=operator_name or "the LeadBeast team",
    )

    # Default golden-set precision for signals until the golden report populates it.
    precisions = golden_precisions or {s: 0.95 for s in cited_names}
    states = {s: resolved[s].state for s in cited_names if s in resolved}

    ctx = PolicyContext(
        action="draft",
        business_id=business.id,
        channel=contact.channel_pref if contact else "email",
        draft_body=body,
        cited_signal_precision=precisions,
        cited_signal_states=states,
        contact_email=contact.email if contact else None,
        contact_phone_e164=contact.phone_e164 if contact else None,
        priority_class=score.cls,
    )
    decision = check(ctx)

    if decision.verdict == "deny":
        return DraftResult(draft=None, decision=decision, cited_signals=cited_names)

    draft = OutreachDraft(
        id=new_id(),
        business_id=business.id,
        campaign_id=campaign_id,
        channel="email" if contact and contact.email else "phone",
        subject=f"Quick question about {business.canonical_name}",
        body=body,
        cited_evidence_ids=[],  # pipeline attaches real evidence ids
        status="draft",
    )
    _ = now()  # keep imports stable
    return DraftResult(draft=draft, decision=decision, cited_signals=cited_names)


def lint_draft(body: str, *, cited_precisions: dict[str, float], cited_states: dict[str, str]) -> Decision:
    """Standalone lint — re-runs policy check over a free-form body."""
    return check(
        PolicyContext(
            action="draft",
            draft_body=body,
            cited_signal_precision=cited_precisions,
            cited_signal_states=cited_states,
        )
    )
