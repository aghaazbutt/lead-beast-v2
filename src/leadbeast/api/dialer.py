"""Dialer board — a call-workflow queue, not an auto-dialer.

LeadBeast does not dial. The operator calls from their own phone. This board
shows an ordered worklist (highest-score first), the business snapshot, the
approved draft as a script, contacts, and a form to log outcome + notes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from leadbeast.core.models import (
    Business,
    CallLog,
    Contact,
    OutreachDraftModel,
    ScoreSnapshot,
)


@dataclass
class DialerRow:
    business_id: str
    business_name: str
    trade: str | None
    phone: str | None
    contact_name: str | None
    contact_role: str | None
    cls: str
    total: float
    draft_id: str | None
    draft_subject: str | None
    draft_body: str | None
    last_call_outcome: str | None
    last_called_at: datetime | None
    call_count: int


async def dialer_queue(
    session: AsyncSession, *, limit: int = 50,
    include_lower: bool = False,
) -> list[DialerRow]:
    """Rank the call worklist. Default: Class A/B/review only (high-intent).

    When `include_lower=True`, C and D are also shown so the operator can
    sweep the long tail.
    """
    latest_snap = (
        select(
            ScoreSnapshot.business_id,
            func.max(ScoreSnapshot.created_at).label("latest"),
        )
        .group_by(ScoreSnapshot.business_id)
        .subquery()
    )
    allowed_classes = ["A", "B", "review", "C", "D"] if include_lower else ["A", "B", "review"]
    stmt = (
        select(Business, ScoreSnapshot)
        .join(
            latest_snap,
            latest_snap.c.business_id == ScoreSnapshot.business_id,
        )
        .where(ScoreSnapshot.created_at == latest_snap.c.latest)
        .where(ScoreSnapshot.business_id == Business.id)
        .where(Business.phone_e164.isnot(None))
        .where(ScoreSnapshot.cls.in_(allowed_classes))
        .order_by(ScoreSnapshot.total.desc())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()

    out: list[DialerRow] = []
    for biz, snap in rows:
        contact = (await session.execute(
            select(Contact).where(Contact.business_id == biz.id).limit(1)
        )).scalar_one_or_none()
        draft = (await session.execute(
            select(OutreachDraftModel).where(OutreachDraftModel.business_id == biz.id)
            .order_by(OutreachDraftModel.created_at.desc()).limit(1)
        )).scalar_one_or_none()
        last_call = (await session.execute(
            select(CallLog).where(CallLog.business_id == biz.id)
            .order_by(CallLog.called_at.desc()).limit(1)
        )).scalar_one_or_none()
        call_count = (await session.execute(
            select(func.count()).select_from(CallLog).where(CallLog.business_id == biz.id)
        )).scalar() or 0

        out.append(DialerRow(
            business_id=str(biz.id),
            business_name=biz.canonical_name,
            trade=biz.trade,
            phone=biz.phone_e164 or (contact.phone_e164 if contact else None),
            contact_name=contact.name if contact else None,
            contact_role=contact.role if contact else None,
            cls=snap.cls,
            total=float(snap.total),
            draft_id=str(draft.id) if draft else None,
            draft_subject=draft.subject if draft else None,
            draft_body=draft.body if draft else None,
            last_call_outcome=last_call.outcome if last_call else None,
            last_called_at=last_call.called_at if last_call else None,
            call_count=int(call_count),
        ))
    return out


VALID_OUTCOMES: set[str] = {
    "connected", "voicemail", "no_answer", "wrong_number",
    "not_interested", "interested", "followup", "do_not_contact",
}


async def log_call(
    session: AsyncSession, *,
    business_id: UUID,
    outcome: str,
    notes: str = "",
    duration_sec: int = 0,
    user_id: str = "web_user",
) -> dict[str, Any] | None:
    if outcome not in VALID_OUTCOMES:
        return None
    draft = (await session.execute(
        select(OutreachDraftModel).where(OutreachDraftModel.business_id == business_id)
        .order_by(OutreachDraftModel.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    contact = (await session.execute(
        select(Contact).where(Contact.business_id == business_id).limit(1)
    )).scalar_one_or_none()

    row = CallLog(
        business_id=business_id,
        contact_id=contact.id if contact else None,
        draft_id=draft.id if draft else None,
        user_id=user_id,
        outcome=outcome,
        notes=notes or None,
        duration_sec=max(0, int(duration_sec)),
    )
    session.add(row)

    # Flip the draft status to reflect what happened on the call.
    if draft is not None:
        if outcome == "do_not_contact":
            draft.status = "rejected"
        elif outcome == "interested":
            draft.status = "sent"
        elif outcome in ("connected", "voicemail", "followup") and draft.status in ("draft", "approved"):
            draft.status = "sent"

    await session.flush()
    return {
        "id": str(row.id),
        "outcome": row.outcome,
        "called_at": row.called_at.isoformat() if row.called_at else None,
    }


async def dialer_counts(session: AsyncSession) -> dict[str, int]:
    """Summary stats for the dialer header."""
    total = (await session.execute(
        select(func.count()).select_from(CallLog)
    )).scalar() or 0
    today = (await session.execute(
        select(func.count()).select_from(CallLog)
        .where(CallLog.called_at >= func.date_trunc('day', func.now()))
    )).scalar() or 0
    interested = (await session.execute(
        select(func.count()).select_from(CallLog).where(CallLog.outcome == "interested")
    )).scalar() or 0
    return {
        "total_calls": int(total),
        "calls_today": int(today),
        "interested": int(interested),
    }
