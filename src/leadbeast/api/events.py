"""Server-Sent Events (SSE) endpoints — live updates without JS libraries.

Streams `data: <json>\\n\\n` chunks on a polling interval. Each stream closes
after `max_duration_s` to let the client reconnect fresh (keeps memory bounded).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select

from leadbeast.api.campaigns import campaign_detail
from leadbeast.api.queries import opportunity_stats
from leadbeast.core.db import session_scope
from leadbeast.core.logging import get_logger
from leadbeast.core.models import ScoreSnapshot

logger = get_logger(__name__)

router = APIRouter()

_POLL_SECONDS = 3
_MAX_STREAM_SECONDS = 120  # browser will auto-reconnect after


def _sse(data: dict) -> str:
    return f"data: {json.dumps(data, default=str)}\n\n"


async def _tick(generator: AsyncIterator[str]) -> AsyncIterator[bytes]:
    async for chunk in generator:
        yield chunk.encode("utf-8")


@router.get("/events/campaign/{campaign_id}")
async def events_campaign(campaign_id: str) -> StreamingResponse:
    """Stream campaign detail snapshot every few seconds."""

    async def stream() -> AsyncIterator[str]:
        # Initial comment keeps proxies happy
        yield ": connected\n\n"
        elapsed = 0
        try:
            cid = UUID(campaign_id)
        except ValueError:
            yield _sse({"error": "bad_campaign_id"})
            return
        while elapsed < _MAX_STREAM_SECONDS:
            try:
                async with session_scope() as s:
                    data = await campaign_detail(s, campaign_id=cid)
                if data is None:
                    yield _sse({"error": "not_found"})
                    return
                yield _sse({
                    "status": data["status"],
                    "scored": data["scored"],
                    "discovered": data["discovered"],
                    "waiting": data["waiting"],
                    "class_counts": data["class_counts"],
                })
            except Exception as e:
                logger.warning("sse.campaign_error", error=str(e))
                yield _sse({"error": str(e)})
            await asyncio.sleep(_POLL_SECONDS)
            elapsed += _POLL_SECONDS

    return StreamingResponse(
        _tick(stream()),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # disable Nginx buffering
            "Connection": "keep-alive",
        },
    )


@router.get("/events/opportunities")
async def events_opportunities(campaign: str | None = None) -> StreamingResponse:
    """Stream opportunity stat cards every few seconds."""

    campaign_uuid: UUID | None = None
    if campaign:
        try:
            campaign_uuid = UUID(campaign)
        except ValueError:
            pass

    async def stream() -> AsyncIterator[str]:
        yield ": connected\n\n"
        elapsed = 0
        last_latest: str | None = None
        while elapsed < _MAX_STREAM_SECONDS:
            try:
                async with session_scope() as s:
                    stats = await opportunity_stats(s, campaign_id=campaign_uuid)
                    # Latest snapshot timestamp — client uses this to know if a
                    # refresh is worth it.
                    latest = (await s.execute(
                        select(func.max(ScoreSnapshot.created_at))
                    )).scalar()
                latest_s = latest.isoformat() if latest else ""
                yield _sse({
                    "stats": stats,
                    "latest_snapshot_at": latest_s,
                    "changed": latest_s != last_latest,
                })
                last_latest = latest_s
            except Exception as e:
                logger.warning("sse.opp_error", error=str(e))
            await asyncio.sleep(_POLL_SECONDS)
            elapsed += _POLL_SECONDS

    return StreamingResponse(
        _tick(stream()),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
