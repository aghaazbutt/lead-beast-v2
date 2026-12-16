"""FastAPI app entry — mounts routers, templates, static.

Dev Spec §14: server-rendered via Jinja + HTMX, same service functions as the
JSON API and CLI. No business logic in route handlers.
"""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from leadbeast.api.queries import business_360, opportunity_rows, opportunity_stats
from leadbeast.core.clock import now
from leadbeast.core.config import get_settings
from leadbeast.core.db import session_scope
from leadbeast.core.logging import configure_logging, get_logger

configure_logging()
logger = get_logger(__name__)

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "web" / "templates"
_STATIC_DIR = Path(__file__).resolve().parent.parent / "web" / "static"

templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
# Register plain-label filters so templates can call {{ 'has_website' | plain }}
from leadbeast.web.plain_labels import plain as _plain, plain_state as _plain_state
templates.env.filters["plain"] = _plain
templates.env.filters["plain_state"] = _plain_state

# SSE endpoints for live updates on long-running worker tasks
from leadbeast.api.events import router as _events_router
# will be included below after `app` is created

app = FastAPI(
    title="LeadBeast",
    version="0.1.0",
    description="Personal, offer-first lead discovery engine",
)

# Mount SSE routes
app.include_router(_events_router)

if _STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


# ---- HTTP Basic auth (Dev Spec §11 personal-use security) ------------------
# Enabled whenever LB_OWNER_PASS is set. Paths in _AUTH_SKIP bypass auth so
# browser health checks, static assets and in-page HTMX widgets still work.

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response as _Response
import base64 as _b64
import secrets as _secrets

_AUTH_SKIP_PREFIXES = ("/static/", "/health", "/favicon")


class BasicAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        s = get_settings()
        pw = s.owner_pass.get_secret_value() if hasattr(s, "owner_pass") else ""
        if not pw:
            return await call_next(request)
        path = request.url.path or "/"
        if any(path.startswith(p) for p in _AUTH_SKIP_PREFIXES):
            return await call_next(request)
        header = request.headers.get("authorization", "")
        ok = False
        if header.lower().startswith("basic "):
            try:
                creds = _b64.b64decode(header[6:]).decode("utf-8", "ignore")
                user, _, pw_in = creds.partition(":")
                ok = (
                    _secrets.compare_digest(user, s.owner_user)
                    and _secrets.compare_digest(pw_in, pw)
                )
            except Exception:
                ok = False
        if not ok:
            return _Response(
                content="LeadBeast — authorization required",
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="LeadBeast"'},
            )
        return await call_next(request)


app.add_middleware(BasicAuthMiddleware)


@app.get("/health", response_class=JSONResponse)
async def health() -> dict:
    """Liveness probe — used by Docker healthcheck and smoke tests."""
    settings = get_settings()
    return {
        "status": "ok",
        "time": now().isoformat(),
        "env": settings.environment,
        "model_client": settings.model_client,
    }


@app.get("/api/ai/test", response_class=JSONResponse)
async def ai_test(prompt: str = "Say 'hello' in exactly one word.") -> JSONResponse:
    """Smoke-test the configured LLM provider end-to-end."""
    from leadbeast.ai.client import get_model_client
    try:
        client = get_model_client()
        healthy = await client.health()
        if not healthy:
            return JSONResponse({"provider": client.name, "ok": False, "error": "no_api_key_or_unreachable"})
        text = await client.text(prompt, max_tokens=300)
        return JSONResponse({"provider": client.name, "ok": True, "response": text.strip()})
    except Exception as e:
        return JSONResponse({"provider": "unknown", "ok": False, "error": str(e)}, status_code=500)


@app.get("/", response_class=HTMLResponse)
async def home(request: Request) -> HTMLResponse:
    """Landing page — redirects to Opportunities once a campaign exists."""
    return templates.TemplateResponse(
        request, "home.html", {"operator": get_settings().operator_name}
    )


@app.get("/opportunities", response_class=HTMLResponse)
async def opportunities(
    request: Request,
    campaign: str | None = None,
    cls: str | None = None,
    gap: str | None = None,
    sort: str = "score_desc",
    page: int = 1,
    per_page: int = 50,
) -> HTMLResponse:
    from sqlalchemy import select as _select
    from leadbeast.api.campaigns import unprocessed_count
    from leadbeast.api.queries import opportunity_count, pending_discovered_rows
    from leadbeast.core.models import Campaign as _Campaign, ScoreSnapshot
    campaign_uuid: UUID | None = None
    if campaign:
        try:
            campaign_uuid = UUID(campaign)
        except ValueError:
            campaign_uuid = None
    campaign_name = None
    campaigns_for_dropdown: list[dict] = []
    page = max(1, int(page))
    per_page = min(200, max(10, int(per_page)))
    offset = (page - 1) * per_page
    # v1.4 §7.1 — Hidden tab
    view = request.query_params.get("view", "")
    only_hidden = (view == "hidden")
    latest_banner = None
    total = 0
    try:
        async with session_scope() as s:
            rows = await opportunity_rows(
                s, limit=per_page, offset=offset,
                campaign_id=campaign_uuid,
                cls_filter=cls, gap_filter=gap, sort=sort,
                only_hidden=only_hidden,
            )
            total = await opportunity_count(
                s, campaign_id=campaign_uuid, cls_filter=cls, only_hidden=only_hidden,
            )
            # Discovered-but-not-yet-scored — shown so the operator sees the
            # discovery output immediately instead of staring at an empty page
            # while the queue grinds.
            pending = await pending_discovered_rows(
                s, campaign_id=campaign_uuid, limit=50,
            ) if not only_hidden else []
            stats = await opportunity_stats(s, campaign_id=campaign_uuid)
            unprocessed = await unprocessed_count(s)
            # Dropdown options
            camps = (await s.execute(
                _select(_Campaign).where(_Campaign.status != "deleted")
                .order_by(_Campaign.created_at.desc()).limit(50)
            )).scalars().all()
            campaigns_for_dropdown = [
                {"id": str(c.id), "name": c.name, "area": c.area} for c in camps
            ]
            if campaign_uuid is not None:
                c = await s.get(_Campaign, campaign_uuid)
                if c is not None:
                    campaign_name = c.name
            # Latest-campaign banner: when no campaign filter is active, surface
            # the newest campaign so a freshly-discovered run (eg. Lahore) is
            # one click away even if its leads rank below US leads by score.
            latest_banner = None
            if campaign_uuid is None and camps:
                from sqlalchemy import func as _f
                latest = camps[0]
                lcnt = (await s.execute(
                    _select(_f.count(_f.distinct(ScoreSnapshot.business_id)))
                    .where(ScoreSnapshot.campaign_id == latest.id)
                )).scalar() or 0
                if lcnt > 0:
                    latest_banner = {
                        "id": str(latest.id),
                        "name": latest.name,
                        "area": latest.area,
                        "count": int(lcnt),
                    }
    except Exception as e:
        logger.warning("opportunities.db_error", error=str(e))
        rows, stats, unprocessed, pending = [], {"businesses": 0, "scored": 0, "class_a_b": 0}, 0, []
    return templates.TemplateResponse(
        request,
        "opportunities.html",
        {
            "rows": rows, "stats": stats, "unprocessed": unprocessed,
            "pending": pending,
            "campaigns_for_dropdown": campaigns_for_dropdown,
            "latest_banner": latest_banner,
            "active_campaign_id": campaign or "",
            "active_campaign_name": campaign_name,
            "active_cls": cls or "",
            "active_gap": gap or "",
            "active_sort": sort,
            "active_view": view,
            "only_hidden": only_hidden,
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": max(1, (total + per_page - 1) // per_page),
            "has_next_page": (offset + len(rows)) < total,
        },
    )


@app.get("/api/opportunities")
async def api_opportunities(
    campaign: str | None = None,
    cls: str | None = None,
    page: int = 1,
    per_page: int = 50,
    sort: str = "score_desc",
) -> dict:
    """JSON contract for opportunities list — pagination aware.

    Shape: { page, per_page, total, total_pages, rows: [...] }
    """
    from leadbeast.api.queries import opportunity_count
    cu: UUID | None = None
    if campaign:
        try:
            cu = UUID(campaign)
        except ValueError:
            cu = None
    page = max(1, int(page))
    per_page = min(200, max(1, int(per_page)))
    offset = (page - 1) * per_page
    async with session_scope() as s:
        rows = await opportunity_rows(
            s, limit=per_page, offset=offset, campaign_id=cu, cls_filter=cls, sort=sort,
        )
        total = await opportunity_count(s, campaign_id=cu, cls_filter=cls)
    return {
        "page": page,
        "per_page": per_page,
        "total": total,
        "total_pages": max(1, (total + per_page - 1) // per_page),
        "rows": [
            {
                "business_id": str(r.business_id),
                "name": r.name,
                "trade": r.trade,
                "size_band": r.size_band,
                "cls": r.cls,
                "total": r.total,
                "gap_summary": r.gap_summary,
                "status": r.status,
                "phone": r.phone,
            } for r in rows
        ],
    }


@app.get("/campaigns", response_class=HTMLResponse)
async def campaigns_list_page(request: Request) -> HTMLResponse:
    from leadbeast.api.campaigns import list_campaigns, unprocessed_count
    try:
        async with session_scope() as s:
            campaigns = await list_campaigns(s)
            unprocessed = await unprocessed_count(s)
    except Exception as e:
        logger.warning("campaigns_list.error", error=str(e))
        campaigns, unprocessed = [], 0
    return templates.TemplateResponse(
        request, "campaigns_list.html",
        {"campaigns": campaigns, "unprocessed": unprocessed},
    )


@app.post("/campaigns/process-all", response_class=HTMLResponse)
async def campaigns_process_all(request: Request) -> HTMLResponse:
    """Enqueue process_business for every discovered-but-unscored business.

    Fires off Procrastinate tasks and returns immediately so the UI isn't blocked.
    Falls back to running inline (as before) if the worker isn't reachable.
    """
    from pathlib import Path
    from fastapi.responses import RedirectResponse
    from sqlalchemy import select
    from leadbeast.api.campaigns import unprocessed_business_ids
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import Campaign, Offer, Pack as PackRow
    from leadbeast.packs.loader import load_pack

    try:
        pack_spec = load_pack(Path("packs/visibility_gap"))
        async with session_scope() as s:
            offer = (await s.execute(select(Offer))).scalars().first()
            if offer is None:
                offer = Offer(
                    name="Visibility audit and fix",
                    monthly_fee=149.0, customer_value_low=357.0, customer_value_high=745.0,
                )
                s.add(offer); await s.flush()
            pack_row = (await s.execute(
                select(PackRow).where(PackRow.name == pack_spec.id, PackRow.version == pack_spec.version)
            )).scalar_one_or_none()
            if pack_row is None:
                raise RuntimeError("pack not seeded")
            camp = (await s.execute(
                select(Campaign).where(Campaign.name == "process-all").limit(1)
            )).scalar_one_or_none()
            if camp is None:
                camp = Campaign(
                    id=new_id(), offer_id=offer.id, pack_id=pack_row.id,
                    name="process-all", area="any", size_min=1, size_max=25, status="running",
                )
                s.add(camp); await s.flush()
            ids = await unprocessed_business_ids(s, limit=200)

        # Try to enqueue on the Procrastinate worker first.
        try:
            from leadbeast.jobs.app import process_business_task, procrastinate_app
            async with procrastinate_app.open_async():
                for bid in ids:
                    await process_business_task.defer_async(
                        business_id=str(bid),
                        campaign_id=str(camp.id),
                        pack_dir="packs/visibility_gap",
                    )
            logger.info("process_all.enqueued", count=len(ids))
        except Exception as e:
            # Fallback: synchronous inline — same behaviour as before Procrastinate.
            logger.warning("process_all.enqueue_failed_falling_back_inline", error=str(e))
            from leadbeast.jobs.pipeline import process_business
            async with session_scope() as s2:
                for bid in ids:
                    try:
                        await process_business(
                            s2, business_id=bid, campaign_id=camp.id, pack=pack_spec,
                        )
                    except Exception as pe:
                        logger.warning("process_all.one_failed", bid=str(bid), error=str(pe))
    except Exception as e:
        logger.warning("process_all.error", error=str(e))
    return RedirectResponse("/opportunities", status_code=303)  # type: ignore[return-value]


@app.post("/campaigns/{campaign_id}/delete", response_class=HTMLResponse)
async def campaigns_delete(request: Request, campaign_id: str) -> HTMLResponse:
    from fastapi.responses import RedirectResponse
    from leadbeast.api.campaigns import delete_campaign
    try:
        async with session_scope() as s:
            await delete_campaign(s, campaign_id=UUID(campaign_id))
    except Exception as e:
        logger.warning("campaign_delete.error", error=str(e))
    return RedirectResponse("/campaigns", status_code=303)  # type: ignore[return-value]


@app.get("/campaigns/{campaign_id}", response_class=HTMLResponse)
async def campaigns_detail_page(
    request: Request, campaign_id: str, just_queued: str = "",
) -> HTMLResponse:
    # Static paths under /campaigns/* (new, discover, process, process-all) are
    # declared below this handler — route order means starlette would match
    # them here first. Delegate the static ones inline.
    if campaign_id == "new":
        from leadbeast.sources.trades import known_trades
        return templates.TemplateResponse(
            request, "campaign_studio.html",
            {"trades": known_trades()},
        )
    from leadbeast.api.campaigns import campaign_detail
    data: dict | None = None
    try:
        async with session_scope() as s:
            data = await campaign_detail(s, campaign_id=UUID(campaign_id))
    except Exception as e:
        logger.warning("campaign_detail.error", error=str(e))
    if data is None:
        return HTMLResponse("Campaign not found", status_code=404)
    return templates.TemplateResponse(
        request, "campaign_detail.html", {"c": data, "just_queued": bool(just_queued)},
    )


@app.post("/campaigns/{campaign_id}/edit", response_class=HTMLResponse)
async def campaigns_edit(
    request: Request, campaign_id: str,
    name: str = Form(""),
    area: str = Form(""),
    size_min: int = Form(1),
    size_max: int = Form(25),
    score_threshold: int = Form(70),
    budget_cap_cents: int = Form(3000),
) -> HTMLResponse:
    from fastapi.responses import RedirectResponse
    from leadbeast.api.campaigns import update_campaign
    try:
        async with session_scope() as s:
            await update_campaign(
                s, campaign_id=UUID(campaign_id),
                name=name, area=area, size_min=size_min, size_max=size_max,
                score_threshold=score_threshold, budget_cap_cents=budget_cap_cents,
            )
    except Exception as e:
        logger.warning("campaign_edit.error", error=str(e))
    return RedirectResponse(f"/campaigns/{campaign_id}", status_code=303)  # type: ignore[return-value]


@app.post("/campaigns/{campaign_id}/status", response_class=HTMLResponse)
async def campaigns_set_status(
    request: Request, campaign_id: str, status: str = Form(...),
) -> HTMLResponse:
    from fastapi.responses import RedirectResponse
    from leadbeast.api.campaigns import set_campaign_status
    try:
        async with session_scope() as s:
            await set_campaign_status(s, campaign_id=UUID(campaign_id), status=status)
    except Exception as e:
        logger.warning("campaign_status.error", error=str(e))
    return RedirectResponse(f"/campaigns/{campaign_id}", status_code=303)  # type: ignore[return-value]


@app.post("/campaigns/{campaign_id}/rerun", response_class=HTMLResponse)
async def campaigns_rerun(
    request: Request, campaign_id: str,
    radius_km: float = Form(5.0), limit: int = Form(20),
) -> HTMLResponse:
    """Re-run discovery for this campaign, then enqueue processing (one button).

    The second half — enqueue process_business for every discovered business
    that still lacks a snapshot — used to be a separate 'Process this
    campaign' click. Doing both from one action means a successful rerun
    always leaves the campaign in a state where scoring will complete on its
    own, with no second manual step.
    """
    from fastapi.responses import RedirectResponse
    from leadbeast.core.models import Campaign as _Campaign
    from leadbeast.geo.geocoder import geocode
    from leadbeast.jobs.pipeline import discover_only
    discovered_ids: list[UUID] = []
    try:
        async with session_scope() as s:
            c = await s.get(_Campaign, UUID(campaign_id))
            if c is None:
                return HTMLResponse("Campaign not found", status_code=404)
            g = await geocode(c.area)
            if g is None:
                logger.warning("campaign_rerun.geocode_failed", area=c.area)
                return RedirectResponse(f"/campaigns/{campaign_id}", status_code=303)  # type: ignore[return-value]
            c.status = "discovering"
            await s.flush()
            # Campaign has no `trade` column yet; names are built as
            # "{trade} @ {area} gap=…" by /campaigns/discover, so parse it back
            # out. Without this, discover_only passes no trade to Overture and
            # we get every business in the bbox (cafes, law offices, Pizza Hut
            # in a "roofing" campaign).
            trade = c.name.split(" @ ", 1)[0].strip().lower() if " @ " in c.name else None
            categories = [trade] if trade else None
            src, new, merged, discovered_ids = await discover_only(
                s, campaign_id=c.id, lat=g.lat, lng=g.lng,
                radius_km=radius_km, limit=limit, area_label=c.area,
                categories=categories,
            )
            c.status = "discovered"
        logger.info("campaign.reran", campaign=campaign_id, trade=trade,
                    source_records=src, new=new)
    except Exception as e:
        logger.warning("campaign_rerun.error", error=str(e))
        return RedirectResponse(f"/campaigns/{campaign_id}", status_code=303)  # type: ignore[return-value]

    enqueued = await _enqueue_processing(campaign_id, discovered_ids)
    logger.info("campaign.rerun.processing_enqueued", campaign=campaign_id, count=enqueued)
    return RedirectResponse(
        f"/campaigns/{campaign_id}?processing={enqueued}", status_code=303,
    )  # type: ignore[return-value]


async def _enqueue_processing(campaign_id: str, business_ids: list[UUID]) -> int:
    """Enqueue process_business for each id. Procrastinate first, inline fallback."""
    if not business_ids:
        return 0
    try:
        from leadbeast.jobs.app import process_business_task, procrastinate_app
        async with procrastinate_app.open_async():
            for bid in business_ids:
                await process_business_task.defer_async(
                    business_id=str(bid),
                    campaign_id=campaign_id,
                    pack_dir="packs/visibility_gap",
                )
        return len(business_ids)
    except Exception as enq_err:
        from pathlib import Path
        from leadbeast.jobs.pipeline import process_business
        from leadbeast.packs.loader import load_pack
        pack_spec = load_pack(Path("packs/visibility_gap"))
        logger.warning("campaign.enqueue_failed_falling_back_inline", error=str(enq_err))
        done = 0
        async with session_scope() as s2:
            for bid in business_ids:
                try:
                    await process_business(
                        s2, business_id=bid, campaign_id=UUID(campaign_id), pack=pack_spec,
                    )
                    done += 1
                except Exception as pe:
                    logger.warning("campaign.one_inline_failed", bid=str(bid), error=str(pe))
        return done


@app.post("/campaigns/{campaign_id}/process-all", response_class=HTMLResponse)
async def campaign_process_all(request: Request, campaign_id: str) -> HTMLResponse:
    """Enqueue process_business for every business discovered under THIS campaign.

    Uses SourceRecord.campaign_id → business_id lineage (added in migration
    b8d02f3e9c42). Prior campaigns without that lineage fall back to all
    businesses lacking a snapshot for this campaign.
    """
    from fastapi.responses import RedirectResponse
    from sqlalchemy import select as _select
    from leadbeast.core.models import Campaign as _Campaign, ScoreSnapshot as _Snap, SourceRecord as _SR
    campaign_uuid = UUID(campaign_id)
    enqueued = 0
    inline_fallback = 0
    try:
        async with session_scope() as s:
            camp = await s.get(_Campaign, campaign_uuid)
            if camp is None:
                return HTMLResponse("Campaign not found", status_code=404)

            # Businesses discovered under this campaign that don't yet have a
            # snapshot scoped to it.
            already_scored = set((await s.execute(
                _select(_Snap.business_id).where(_Snap.campaign_id == campaign_uuid)
            )).scalars().all())
            candidate_ids = [
                bid for bid in (await s.execute(
                    _select(_SR.business_id).where(
                        _SR.campaign_id == campaign_uuid,
                        _SR.business_id.isnot(None),
                    ).distinct()
                )).scalars().all()
                if bid not in already_scored
            ]

        # Try Procrastinate first
        try:
            from leadbeast.jobs.app import process_business_task, procrastinate_app
            async with procrastinate_app.open_async():
                for bid in candidate_ids:
                    await process_business_task.defer_async(
                        business_id=str(bid),
                        campaign_id=campaign_id,
                        pack_dir="packs/visibility_gap",
                    )
                    enqueued += 1
            logger.info("campaign.process_all.enqueued",
                        campaign=campaign_id, count=enqueued)
        except Exception as enq_err:
            # Inline fallback — slow but at least progresses
            from pathlib import Path
            from leadbeast.jobs.pipeline import process_business
            from leadbeast.packs.loader import load_pack
            pack_spec = load_pack(Path("packs/visibility_gap"))
            logger.warning("campaign.process_all.enqueue_failed_falling_back",
                           error=str(enq_err))
            async with session_scope() as s2:
                for bid in candidate_ids:
                    try:
                        await process_business(
                            s2, business_id=bid, campaign_id=campaign_uuid, pack=pack_spec,
                        )
                        inline_fallback += 1
                    except Exception as pe:
                        logger.warning("campaign.process_all.one_failed", bid=str(bid), error=str(pe))
    except Exception as e:
        logger.warning("campaign_process_all.error", error=str(e))
    return RedirectResponse(f"/campaigns/{campaign_id}?processing={enqueued or inline_fallback}", status_code=303)  # type: ignore[return-value]


@app.get("/business/{business_id}", response_class=HTMLResponse)
async def business_360_page(request: Request, business_id: str) -> HTMLResponse:
    from fastapi.responses import RedirectResponse
    from sqlalchemy import select as _select
    from leadbeast.api.business_360_query import rich_business_360
    from leadbeast.core.models import Business as _Business, ScoreSnapshot as _Snap

    # Shortcut: /business/latest → redirect to the most recently scored business.
    if business_id in ("latest", "top", "best"):
        try:
            async with session_scope() as s:
                snap = (await s.execute(
                    _select(_Snap).order_by(_Snap.total.desc()).limit(1)
                )).scalar_one_or_none()
                if snap is None:
                    biz = (await s.execute(
                        _select(_Business).order_by(_Business.created_at.desc()).limit(1)
                    )).scalar_one_or_none()
                    if biz is None:
                        return templates.TemplateResponse(
                            request, "business_360.html",
                            {"business_id": "none", "empty_reason": "no_businesses"},
                            status_code=200,
                        )
                    return RedirectResponse(f"/business/{biz.id}", status_code=303)  # type: ignore[return-value]
                return RedirectResponse(f"/business/{snap.business_id}", status_code=303)  # type: ignore[return-value]
        except Exception as e:
            logger.warning("business_latest.error", error=str(e))

    try:
        biz_uuid = UUID(business_id)
    except ValueError:
        return templates.TemplateResponse(
            request, "business_360.html",
            {"business_id": business_id, "empty_reason": "bad_id"},
            status_code=400,
        )

    try:
        async with session_scope() as s:
            data = await rich_business_360(s, business_id=biz_uuid)
    except Exception as e:
        logger.warning("business360.error", error=str(e))
        data = {}
    return templates.TemplateResponse(
        request,
        "business_360.html",
        {"business_id": business_id, **data},
    )


@app.post("/drafts/{draft_id}/decision", response_class=HTMLResponse)
async def draft_decision(
    request: Request, draft_id: str,
    decision: str = Form(...),
    edited_body: str = Form(""),
) -> HTMLResponse:
    from fastapi.responses import RedirectResponse
    from sqlalchemy import select as _select
    from leadbeast.core.models import (
        Approval, Business as _Business, Contact as _Contact,
        CrmSync, OutreachDraftModel, ScoreSnapshot as _Snap,
    )
    try:
        draft_uuid = UUID(draft_id)
        async with session_scope() as s:
            draft = await s.get(OutreachDraftModel, draft_uuid)
            if draft is None:
                return HTMLResponse("Draft not found", status_code=404)
            if decision == "approve":
                draft.status = "approved"
            elif decision == "reject":
                draft.status = "rejected"
            elif decision == "edit" and edited_body:
                draft.body = edited_body
                draft.status = "draft"
            s.add(Approval(
                draft_id=draft.id,
                user_id="web_user",
                decision=decision,
                edited_body=edited_body if decision == "edit" else None,
            ))
            business_id = str(draft.business_id)
            business_uuid = draft.business_id
            draft_body_final = edited_body if (decision == "edit" and edited_body) else draft.body
            draft_subject = draft.subject
    except Exception as e:
        logger.warning("draft_decision.error", error=str(e))
        return HTMLResponse(f"Error: {e}", status_code=500)

    # EspoCRM push on approve — out of the main transaction so a CRM glitch
    # doesn't roll back the approval record itself.
    if decision == "approve":
        try:
            settings = get_settings()
            api_key = settings.espocrm_api_key.get_secret_value() if hasattr(settings, "espocrm_api_key") else ""
            if api_key:
                from leadbeast.crm.espo import EspoCrmAdapter
                from leadbeast.domain.business import Business as _BizDom, Contact as _ContactDom
                async with session_scope() as s2:
                    biz_row = await s2.get(_Business, business_uuid)
                    snap = (await s2.execute(
                        _select(_Snap).where(_Snap.business_id == business_uuid)
                        .order_by(_Snap.created_at.desc()).limit(1)
                    )).scalar_one_or_none()
                    contact_row = (await s2.execute(
                        _select(_Contact).where(_Contact.business_id == business_uuid).limit(1)
                    )).scalar_one_or_none()
                    if biz_row is not None:
                        biz_dom = _BizDom(
                            id=biz_row.id, canonical_name=biz_row.canonical_name,
                            phone_e164=biz_row.phone_e164, domain=biz_row.domain,
                            address=biz_row.address, trade=biz_row.trade,
                            size_band=biz_row.size_band or "unknown",
                            operating_style=biz_row.operating_style or "unknown",
                            status=biz_row.status,
                        )
                        contact_dom = None
                        if contact_row is not None:
                            try:
                                contact_dom = _ContactDom(
                                    id=contact_row.id, business_id=contact_row.business_id,
                                    name=contact_row.name, role=contact_row.role,
                                    email=contact_row.email, phone_e164=contact_row.phone_e164,
                                    channel_pref=contact_row.channel_pref,
                                    contact_type=contact_row.contact_type,
                                    confidence=float(contact_row.confidence),
                                    verified_at=contact_row.verified_at,
                                    source_url=contact_row.source_url,
                                )
                            except Exception:
                                contact_dom = None
                        crm_id = await EspoCrmAdapter().push_approved_draft(
                            business=biz_dom,
                            draft_body=draft_body_final,
                            draft_subject=draft_subject,
                            contact=contact_dom,
                            score=float(snap.total) if snap else 0.0,
                            cls=snap.cls if snap else "?",
                        )
                        if crm_id:
                            import hashlib as _hash
                            s2.add(CrmSync(
                                business_id=business_uuid,
                                crm="espocrm",
                                crm_id=crm_id,
                                hash=_hash.sha256(draft_id.encode()).hexdigest()[:16],
                            ))
                            logger.info("espocrm.pushed", business=business_id, crm_id=crm_id)
        except Exception as e:
            logger.warning("espocrm.push_failed", error=str(e))

    return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]


@app.post("/business/{business_id}/draft", response_class=HTMLResponse)
async def business_generate_draft(request: Request, business_id: str) -> HTMLResponse:
    """Generate a draft for a business on demand."""
    from pathlib import Path
    from fastapi.responses import RedirectResponse
    from sqlalchemy import select
    from leadbeast.core.models import Campaign
    from leadbeast.jobs.pipeline import _persist_draft
    from leadbeast.packs.loader import load_pack
    try:
        biz_uuid = UUID(business_id)
        pack_spec = load_pack(Path("packs/visibility_gap"))
        async with session_scope() as s:
            camp = (await s.execute(select(Campaign).limit(1))).scalar_one_or_none()
            if camp is None:
                return HTMLResponse("No campaign exists yet", status_code=400)
            await _persist_draft(s, business_id=biz_uuid, campaign_id=camp.id, pack=pack_spec)
    except Exception as e:
        logger.warning("business_draft.error", error=str(e))
    return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]


async def _emit_operator_evidence(
    s, business_id: UUID, signal: str, value: dict, state: str = "observed_yes",
) -> None:
    """Write an evidence_event row tagged source='operator' so every reader
    (report, dialer, draft generator, detector framework) sees the human's
    input as authoritative. Without this, overriding business.domain just
    quietly changes the field but the ledger still says has_website=observed_no
    and the draft keeps claiming 'no website I can find'.
    """
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import EvidenceEventModel
    s.add(EvidenceEventModel(
        id=new_id(),
        business_id=business_id,
        signal=signal,
        state=state,
        value=value,
        source="operator",
        source_url=None,
        detector="operator_override",
        detector_version="1",
        confidence="high",
        observed_at=now(),
    ))


async def _trigger_full_reconverge(business_id: UUID, triggered_by: str = "operator_override") -> int:
    """After a state-changing operator action, enqueue a full process_business
    so every downstream artifact re-converges to the new truth:

      evidence_event   → all detectors re-emit against fresh business.domain/phone/contacts
      score_snapshot   → new snapshot (new cls/total/coverage) scored against new evidence
      gate_result      → 7 gates re-evaluated
      outreach_draft   → already invalidated by _invalidate_stale_draft; new one generated by process_business
      ai_insights      → auto-invalidates (cache key uses snapshot_id)
      audit            → assembler re-runs against new snapshot; triggered_by is recorded
      handoff (queued) → payload rewritten to new website/phone
      opportunities    → class chip + stat cards recompute on next SSE tick
      dialer heat      → _heat_for() recomputes from new snapshot
      campaign counts  → recompute on next SSE tick

    Before this helper, /set-website wrote business.domain + evidence_event +
    deleted the draft, but ScoreSnapshot stayed frozen. Opportunities showed
    the old class, dialer showed the old heat, PDF showed old score — the
    "three sources of truth that drift apart" meta bug.

    Finds the business's canonical campaign (first SourceRecord lineage,
    else the 'on-demand' catch-all). Enqueues ONE process_business_task;
    returns the enqueue count (1 on success, 0 if no campaign found or
    Procrastinate is unreachable).
    """
    from sqlalchemy import select
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import Campaign, Offer, Pack as PackRow, SourceRecord
    try:
        async with session_scope() as s:
            campaign_id = (await s.execute(
                select(SourceRecord.campaign_id).where(
                    SourceRecord.business_id == business_id,
                    SourceRecord.campaign_id.isnot(None),
                ).limit(1)
            )).scalar_one_or_none()
            if campaign_id is None:
                # Fall back to the on-demand catch-all (create if missing)
                campaign = (await s.execute(
                    select(Campaign).where(Campaign.name == "on-demand").limit(1)
                )).scalar_one_or_none()
                if campaign is None:
                    offer = (await s.execute(select(Offer))).scalars().first()
                    pack_row = (await s.execute(select(PackRow).limit(1))).scalars().first()
                    if offer is None or pack_row is None:
                        logger.warning("reconverge.no_seed",
                                       business_id=str(business_id))
                        return 0
                    campaign = Campaign(
                        id=new_id(), offer_id=offer.id, pack_id=pack_row.id,
                        name="on-demand", area="any",
                        size_min=1, size_max=25, status="running",
                    )
                    s.add(campaign)
                    await s.flush()
                campaign_id = campaign.id
    except Exception as e:
        logger.warning("reconverge.lookup_failed",
                       business_id=str(business_id), error=str(e))
        return 0

    try:
        from leadbeast.jobs.app import process_business_task, procrastinate_app
        async with procrastinate_app.open_async():
            await process_business_task.defer_async(
                business_id=str(business_id),
                campaign_id=str(campaign_id),
                pack_dir="packs/visibility_gap",
            )
        logger.info("reconverge.enqueued",
                    business_id=str(business_id), triggered_by=triggered_by)
        return 1
    except Exception as e:
        logger.warning("reconverge.enqueue_failed",
                       business_id=str(business_id), error=str(e))
        return 0


async def _invalidate_stale_draft(s, business_id: UUID) -> None:
    """Delete any outreach_draft tied to this business so the next page view
    (or next /process run) regenerates it against the fresh evidence. Keeps
    the dialer / report from quoting a stale "no website I can find" line
    after the operator pasted the real URL.
    """
    from sqlalchemy import delete, select
    from leadbeast.core.models import Approval, OutreachDraftModel
    draft_ids = (await s.execute(
        select(OutreachDraftModel.id).where(OutreachDraftModel.business_id == business_id)
    )).scalars().all()
    if draft_ids:
        try:
            await s.execute(delete(Approval).where(Approval.draft_id.in_(draft_ids)))
        except Exception:
            pass  # best-effort — Approval FK may not exist in older schemas
        await s.execute(
            delete(OutreachDraftModel).where(OutreachDraftModel.business_id == business_id)
        )


@app.post("/business/{business_id}/set-website", response_class=HTMLResponse)
async def business_set_website(
    request: Request, business_id: str, domain: str = Form(...),
) -> HTMLResponse:
    """Operator manual override — paste the real website when auto-discovery
    missed it. Writes business.domain AND emits has_website=observed_yes from
    source=operator so the evidence ledger (report, dialer, draft generator)
    immediately stops claiming "no website found." Next Re-process runs the
    HTTP probes and scrapes contacts from the operator-set URL."""
    from fastapi.responses import RedirectResponse
    from sqlalchemy import update
    from urllib.parse import urlparse
    from leadbeast.core.models import Business as _Business
    raw = (domain or "").strip()
    if not raw:
        return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]
    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if "." not in host:
        return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]
    try:
        async with session_scope() as s:
            biz_uuid = UUID(business_id)
            await s.execute(
                update(_Business).where(_Business.id == biz_uuid)
                .values(domain=host, domain_confirmed_by="operator")
            )
            await _emit_operator_evidence(
                s, biz_uuid, "has_website",
                value={"domain": host, "set_by": "operator"},
            )
            await _invalidate_stale_draft(s, biz_uuid)
        # Trigger full re-converge: score_snapshot, draft regen, audit,
        # handoff payload, dialer heat all pick up the new domain.
        await _trigger_full_reconverge(biz_uuid, triggered_by="set_website")
        logger.info("business.set_website.ok", business_id=business_id, domain=host)
    except Exception as e:
        logger.warning("business.set_website.error",
                       business_id=business_id, error=str(e))
    return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]


@app.post("/business/{business_id}/confirm-website", response_class=HTMLResponse)
async def business_confirm_website(
    request: Request, business_id: str,
) -> HTMLResponse:
    """Operator approves an auto-discovered domain. Flips
    business.domain_confirmed_by from NULL → 'operator' so the draft,
    dialer heat, and PDF stop treating it as pending. Also enqueues a
    full re-converge in case the previous score/draft was generated
    before anyone trusted the domain enough to use it in the opener."""
    from fastapi.responses import RedirectResponse
    from sqlalchemy import update
    from leadbeast.core.models import Business as _Business
    try:
        biz_uuid = UUID(business_id)
        async with session_scope() as s:
            biz = await s.get(_Business, biz_uuid)
            if biz is None or not biz.domain:
                return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]
            await s.execute(
                update(_Business).where(_Business.id == biz_uuid)
                .values(domain_confirmed_by="operator")
            )
            await _emit_operator_evidence(
                s, biz_uuid, "has_website",
                value={"domain": biz.domain, "confirmed_by": "operator"},
            )
            await _invalidate_stale_draft(s, biz_uuid)
        await _trigger_full_reconverge(biz_uuid, triggered_by="confirm_website")
        logger.info("business.confirm_website.ok",
                    business_id=business_id, domain=biz.domain)
    except Exception as e:
        logger.warning("business.confirm_website.error",
                       business_id=business_id, error=str(e))
    return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]


@app.post("/business/{business_id}/set-phone", response_class=HTMLResponse)
async def business_set_phone(
    request: Request, business_id: str, phone: str = Form(...),
) -> HTMLResponse:
    """Operator manual override for business.phone_e164. Normalises to E.164
    (US) if the input is a plain US 10/11-digit number; otherwise stores as-is
    if it already starts with '+'."""
    from fastapi.responses import RedirectResponse
    from sqlalchemy import update
    from leadbeast.core.models import Business as _Business
    import re
    raw = (phone or "").strip()
    if not raw:
        return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]
    digits = re.sub(r"[^0-9]", "", raw)
    e164 = raw if raw.startswith("+") else (f"+1{digits}" if len(digits) == 10 else (f"+{digits}" if len(digits) == 11 else None))
    if not e164:
        return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]
    try:
        async with session_scope() as s:
            biz_uuid = UUID(business_id)
            await s.execute(
                update(_Business).where(_Business.id == biz_uuid).values(phone_e164=e164)
            )
            # Emit evidence so the dialer/report see the authoritative phone
            # instead of whatever state the detectors last concluded.
            await _emit_operator_evidence(
                s, biz_uuid, "booking_or_call_capture",
                value={"has_phone": True, "phone_e164": e164, "set_by": "operator"},
            )
            await _invalidate_stale_draft(s, biz_uuid)
        await _trigger_full_reconverge(biz_uuid, triggered_by="set_phone")
        logger.info("business.set_phone.ok", business_id=business_id, phone=e164)
    except Exception as e:
        logger.warning("business.set_phone.error", business_id=business_id, error=str(e))
    return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]


@app.post("/business/{business_id}/add-contact", response_class=HTMLResponse)
async def business_add_contact(
    request: Request, business_id: str,
    email: str = Form(""), name: str = Form(""), role: str = Form("generic"),
) -> HTMLResponse:
    """Operator manual add of a Contact row — when the scrape missed the
    real owner's email or you want to force an alternative recipient."""
    from fastapi.responses import RedirectResponse
    from sqlalchemy import select
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import Contact as _Contact
    e = (email or "").strip().lower()
    n = (name or "").strip() or None
    r = (role or "generic").strip() or "generic"
    if not e or "@" not in e:
        return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]
    _needs_reconverge = False
    try:
        async with session_scope() as s:
            # Dedupe per (business, email)
            existing = (await s.execute(
                select(_Contact).where(
                    _Contact.business_id == UUID(business_id),
                    _Contact.email == e,
                )
            )).scalar_one_or_none()
            if existing is None:
                biz_uuid = UUID(business_id)
                s.add(_Contact(
                    id=new_id(), business_id=biz_uuid,
                    email=e, name=n, role=r, contact_type="email",
                    confidence=1.0,  # operator override = max confidence
                    source_url=None,
                ))
                # Mirror as email_contact evidence so report + draft see it
                await _emit_operator_evidence(
                    s, biz_uuid, "email_contact",
                    value={"emails": [e], "role": r, "name": n, "set_by": "operator"},
                )
                await _invalidate_stale_draft(s, biz_uuid)
                _needs_reconverge = True
                logger.info("business.add_contact.ok", business_id=business_id, email=e)
            else:
                # Update role/name if changed — no re-converge needed for a
                # relabel, the contact already feeds downstream.
                if n and not existing.name: existing.name = n
                if r and existing.role != r: existing.role = r
    except Exception as e2:
        logger.warning("business.add_contact.error", business_id=business_id, error=str(e2))
    if _needs_reconverge:
        await _trigger_full_reconverge(UUID(business_id), triggered_by="add_contact")
    return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]


@app.post("/business/{business_id}/process", response_class=HTMLResponse)
async def business_process(request: Request, business_id: str) -> HTMLResponse:
    """Enqueue a re-process for one business and redirect immediately.

    Was inline — ran all 17 detectors synchronously in the HTTP handler
    (~2 min), which made browsers time out and the operator see "nothing
    happened." Now enqueues process_business_task via Procrastinate and
    redirects right away; the queue-status banner on Opportunities shows
    the job moving, and the Business 360 page refreshes with fresh
    evidence on its next load.

    Falls back to inline processing when Procrastinate can't be reached
    (dev without worker, prior behaviour).
    """
    from pathlib import Path
    from fastapi.responses import RedirectResponse
    from sqlalchemy import select
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import Campaign, Offer, Pack as PackRow
    from leadbeast.jobs.pipeline import process_business
    from leadbeast.packs.loader import load_pack
    try:
        biz_uuid = UUID(business_id)
        pack_spec = load_pack(Path("packs/visibility_gap"))
        async with session_scope() as s:
            # Reuse the business's original campaign if available (keeps
            # scoring attached to the real campaign, not a catch-all);
            # fall back to on-demand.
            from leadbeast.core.models import SourceRecord as _SR
            campaign_id = (await s.execute(
                select(_SR.campaign_id).where(
                    _SR.business_id == biz_uuid, _SR.campaign_id.isnot(None)
                ).limit(1)
            )).scalar_one_or_none()

            if campaign_id is None:
                offer = (await s.execute(select(Offer))).scalars().first()
                if offer is None:
                    offer = Offer(
                        name="Visibility audit and fix",
                        monthly_fee=149.0, customer_value_low=357.0, customer_value_high=745.0,
                    )
                    s.add(offer); await s.flush()
                pack_row = (await s.execute(
                    select(PackRow).where(PackRow.name == pack_spec.id, PackRow.version == pack_spec.version)
                )).scalar_one_or_none()
                if pack_row is None:
                    raise RuntimeError("pack not seeded")
                campaign = (await s.execute(
                    select(Campaign).where(Campaign.name == "on-demand").limit(1)
                )).scalar_one_or_none()
                if campaign is None:
                    campaign = Campaign(
                        id=new_id(), offer_id=offer.id, pack_id=pack_row.id,
                        name="on-demand", area="any", size_min=1, size_max=25,
                        status="running",
                    )
                    s.add(campaign); await s.flush()
                campaign_id = campaign.id

        # Enqueue via Procrastinate (fast — just inserts a row)
        try:
            from leadbeast.jobs.app import process_business_task, procrastinate_app
            async with procrastinate_app.open_async():
                await process_business_task.defer_async(
                    business_id=str(biz_uuid),
                    campaign_id=str(campaign_id),
                    pack_dir="packs/visibility_gap",
                )
            logger.info("business.process.enqueued", business_id=business_id)
        except Exception as enq_err:
            logger.warning("business.process.enqueue_failed_falling_back_inline",
                           error=str(enq_err))
            async with session_scope() as s2:
                await process_business(
                    s2, business_id=biz_uuid, campaign_id=campaign_id, pack=pack_spec,
                )
    except Exception as e:
        logger.warning("business_process.error", error=str(e))
    return RedirectResponse(f"/business/{business_id}?processing=1", status_code=303)  # type: ignore[return-value]


@app.get("/campaigns/new", response_class=HTMLResponse)
async def campaign_new(request: Request) -> HTMLResponse:
    from leadbeast.sources.trades import known_trades
    return templates.TemplateResponse(
        request, "campaign_studio.html",
        {"trades": known_trades()},
    )


@app.post("/campaigns/discover", response_class=HTMLResponse)
async def campaign_discover(
    request: Request,
    trade: str = Form("local_services"),
    area: str = Form(""),
    radius_km: float = Form(5.0),
    limit: int = Form(20),
    lat: str = Form(""),
    lng: str = Form(""),
    pack: str = Form("visibility_gap"),
    # Step 1: offer + pricing
    offer_choice: str = Form("visibility_audit"),  # visibility_audit | website_rebuild | custom
    monthly_fee: str = Form(""),
    customer_value: str = Form(""),
    # Step 2: ideal-customer refinements (chips)
    size_band: str = Form("1-25"),
    gap_classes: list[str] = Form(default=[]),
    operating_style_pref: str = Form(""),
    qualification_chips: list[str] = Form(default=[]),
) -> HTMLResponse:
    """Step 1 only: discover businesses + resolve identities. No detectors or scoring.
    Shows the raw list so the operator can pick which to process."""
    from pathlib import Path
    from sqlalchemy import select
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import Business, Campaign, Offer, Pack as PackRow
    from leadbeast.geo.geocoder import geocode
    from leadbeast.jobs.pipeline import discover_only
    from leadbeast.packs.loader import load_pack
    from leadbeast.sources.trades import filters_for_trade

    final_lat: float | None = None
    final_lng: float | None = None
    try:
        if lat and lng:
            final_lat, final_lng = float(lat), float(lng)
    except ValueError:
        final_lat = final_lng = None
    if final_lat is None and area:
        g = await geocode(area)
        if g is not None:
            final_lat, final_lng = g.lat, g.lng
    if final_lat is None:
        final_lat, final_lng = 42.6526, -73.7562

    filters = filters_for_trade(trade)
    pack_spec = load_pack(Path(f"packs/{pack}"))

    # Parse monthly fee + customer value from the Step-1 form inputs.
    def _money(raw: str, fallback: float) -> float:
        try:
            return float("".join(c for c in (raw or "") if c.isdigit() or c == "."))
        except Exception:
            return fallback
        return fallback

    offer_name_map = {
        "visibility_audit": "Visibility audit and fix",
        "website_rebuild": "Website rebuild",
        "custom": "Custom offer",
    }
    chosen_offer_name = offer_name_map.get(offer_choice, "Visibility audit and fix")
    chosen_fee = _money(monthly_fee, 149.0)
    chosen_cv_low = _money(customer_value, 0.0)
    # Parse customer value range like "$357 – $745" into low+high
    cv_low = cv_high = 0.0
    import re as _re
    cv_nums = _re.findall(r"[\d.]+", customer_value or "")
    if cv_nums:
        cv_low = float(cv_nums[0])
        cv_high = float(cv_nums[1]) if len(cv_nums) > 1 else cv_low

    # Size band determines pack choice (1-25 default pack, 5-150 → separate)
    size_min, size_max = (1, 25)
    if "5-150" in (size_band or "") or "150" in (size_band or ""):
        size_min, size_max = (5, 150)

    try:
        async with session_scope() as s:
            # Offer: reuse a matching one if it exists, otherwise create a new one
            offer = (await s.execute(
                select(Offer).where(Offer.name == chosen_offer_name).limit(1)
            )).scalars().first()
            if offer is None:
                offer = Offer(
                    name=chosen_offer_name,
                    monthly_fee=chosen_fee,
                    customer_value_low=cv_low or 357.0,
                    customer_value_high=cv_high or 745.0,
                )
                s.add(offer); await s.flush()
            pack_row = (await s.execute(
                select(PackRow).where(PackRow.name == pack_spec.id, PackRow.version == pack_spec.version)
            )).scalar_one_or_none()
            if pack_row is None:
                raise RuntimeError(f"pack {pack} not seeded.")
            # Campaign name reflects the offer choice + classes picked
            gap_tag = ",".join(c[0] for c in gap_classes) if gap_classes else ""
            name_parts = [f"{trade} @ {area or f'{final_lat:.3f},{final_lng:.3f}'}"]
            if chosen_offer_name != "Visibility audit and fix":
                name_parts.append(f"[{chosen_offer_name}]")
            if gap_tag:
                name_parts.append(f"gap={gap_tag}")
            campaign = Campaign(
                id=new_id(), offer_id=offer.id, pack_id=pack_row.id,
                name=" ".join(name_parts) + f" r={radius_km}km",
                area=area or f"{final_lat},{final_lng}",
                size_min=size_min, size_max=size_max,
                score_threshold=70, status="discovering",
            )
            s.add(campaign); await s.flush()
            campaign_id_str = str(campaign.id)
            logger.info("campaign.created_with_chips", campaign=campaign_id_str,
                        offer=chosen_offer_name, size_band=size_band,
                        gap_classes=gap_classes, qualification=qualification_chips)

        # Try to enqueue discovery on the Procrastinate worker (non-blocking).
        enqueued_via_worker = False
        try:
            from leadbeast.jobs.app import discover_campaign_task, procrastinate_app
            async with procrastinate_app.open_async():
                await discover_campaign_task.defer_async(
                    campaign_id=campaign_id_str,
                    lat=final_lat, lng=final_lng,
                    radius_km=radius_km, limit=limit,
                    trade=trade if trade and trade != "local_services" else None,
                    area_label=area or None,
                )
            logger.info("campaign.discover_enqueued", campaign=campaign_id_str)
            enqueued_via_worker = True
        except Exception as enq_err:
            logger.warning("campaign.discover_enqueue_failed_falling_back_inline",
                           error=str(enq_err))

        if enqueued_via_worker:
            # Return immediately. Operator sees a "discovery queued" page with a
            # link to the campaign detail (which polls for status).
            from fastapi.responses import RedirectResponse
            return RedirectResponse(
                f"/campaigns/{campaign_id_str}?just_queued=1", status_code=303,
            )  # type: ignore[return-value]

        # Fallback: run discovery inline (same behaviour as before)
        async with session_scope() as s:
            sr, nb, merged, created_ids = await discover_only(
                s, campaign_id=UUID(campaign_id_str),
                lat=final_lat, lng=final_lng,
                radius_km=radius_km, limit=limit, categories=filters,
                area_label=area or None,
            )
            camp2 = await s.get(Campaign, UUID(campaign_id_str))
            if camp2 is not None:
                camp2.status = "discovered"

            # Pull the fresh business rows for the preview list
            businesses = (
                await s.execute(
                    select(Business).where(Business.id.in_(created_ids))
                    if created_ids else select(Business).limit(0)
                )
            ).scalars().all()
            preview = [
                {
                    "id": str(b.id), "name": b.canonical_name, "trade": b.trade,
                    "domain": b.domain, "phone": b.phone_e164,
                    "city": (b.address or {}).get("city") if isinstance(b.address, dict) else None,
                }
                for b in businesses
            ]
    except Exception as e:
        logger.warning("campaign_discover.error", error=str(e))
        return templates.TemplateResponse(
            request, "campaign_discover_result.html",
            {"stats": {"source_records": 0, "new": 0, "merged": 0},
             "preview": [], "trade": trade, "area": area, "radius_km": radius_km,
             "lat": final_lat, "lng": final_lng, "campaign_id": "",
             "pack": pack, "error": str(e)},
        )

    return templates.TemplateResponse(
        request, "campaign_discover_result.html",
        {"stats": {"source_records": sr, "new": nb, "merged": merged},
         "preview": preview, "trade": trade, "area": area, "radius_km": radius_km,
         "lat": final_lat, "lng": final_lng,
         "campaign_id": str(campaign.id), "pack": pack},
    )


@app.post("/campaigns/process", response_class=HTMLResponse)
async def campaign_process(
    request: Request,
    campaign_id: str = Form(...),
    pack: str = Form("visibility_gap"),
    business_ids: str = Form(""),
    process_all: str = Form(""),
) -> HTMLResponse:
    """Phase 3.2: enqueue per-business processing + redirect immediately.

    Was inline — ran all 17 detectors synchronously for every business in a
    single HTTP handler, hanging the browser 2-3 minutes on a 50-business
    campaign and leaving the operator thinking the system was dead. Now
    enqueues one process_business_task per selected business via the same
    Procrastinate path /business/{id}/process and /campaigns/{id}/process-all
    use. Browser returns in <200 ms; the yellow queue banner on
    Opportunities shows ETA for the backlog.
    """
    from fastapi.responses import RedirectResponse
    from uuid import UUID as U
    from sqlalchemy import select
    from leadbeast.core.models import Business, Campaign
    enqueued = 0
    try:
        async with session_scope() as s:
            camp = await s.get(Campaign, U(campaign_id))
            if camp is None:
                raise RuntimeError("campaign not found")
            if process_all:
                targets = (await s.execute(select(Business.id))).scalars().all()
            else:
                ids = [U(x.strip()) for x in business_ids.split(",") if x.strip()]
                targets = (await s.execute(
                    select(Business.id).where(Business.id.in_(ids))
                )).scalars().all()
            camp.status = "processing"
        try:
            from leadbeast.jobs.app import process_business_task, procrastinate_app
            async with procrastinate_app.open_async():
                for bid in targets:
                    await process_business_task.defer_async(
                        business_id=str(bid),
                        campaign_id=campaign_id,
                        pack_dir=f"packs/{pack}",
                    )
                    enqueued += 1
        except Exception as enq_err:
            logger.warning("campaign_process.enqueue_failed", error=str(enq_err))
    except Exception as e:
        logger.warning("campaign_process.error", error=str(e))
    return RedirectResponse(
        f"/campaigns/{campaign_id}?processing={enqueued}", status_code=303,
    )  # type: ignore[return-value]


# Legacy alias — keep /campaigns/run working for any old bookmarks.
@app.post("/campaigns/run", response_class=HTMLResponse)
async def campaign_run(
    request: Request,
    trade: str = Form("local_services"),
    area: str = Form(""),
    radius_km: float = Form(5.0),
    limit: int = Form(20),
    lat: str = Form(""),
    lng: str = Form(""),
    pack: str = Form("visibility_gap"),
) -> HTMLResponse:
    """Legacy — runs the full pipeline synchronously (old one-click flow)."""
    from pathlib import Path
    from sqlalchemy import select

    from leadbeast.core.ids import new_id
    from leadbeast.core.models import Campaign, Offer, Pack as PackRow
    from leadbeast.geo.geocoder import geocode
    from leadbeast.jobs.pipeline import full_pipeline
    from leadbeast.packs.loader import load_pack
    from leadbeast.sources.trades import filters_for_trade

    final_lat: float | None = None
    final_lng: float | None = None
    try:
        if lat and lng:
            final_lat, final_lng = float(lat), float(lng)
    except ValueError:
        final_lat = final_lng = None
    if final_lat is None and area:
        g = await geocode(area)
        if g is not None:
            final_lat, final_lng = g.lat, g.lng
    if final_lat is None:
        final_lat, final_lng = 42.6526, -73.7562

    filters = filters_for_trade(trade)
    pack_spec = load_pack(Path(f"packs/{pack}"))

    try:
        async with session_scope() as s:
            offer = (await s.execute(select(Offer))).scalars().first()
            if offer is None:
                offer = Offer(
                    name="Visibility audit and fix",
                    monthly_fee=149.0, customer_value_low=357.0, customer_value_high=745.0,
                )
                s.add(offer)
                await s.flush()
            pack_row = (await s.execute(
                select(PackRow).where(PackRow.name == pack_spec.id, PackRow.version == pack_spec.version)
            )).scalar_one_or_none()
            if pack_row is None:
                raise RuntimeError(f"pack {pack} not seeded. Run `leadbeast seed`.")
            campaign = Campaign(
                id=new_id(), offer_id=offer.id, pack_id=pack_row.id,
                name=f"{trade} @ {area or f'{final_lat:.3f},{final_lng:.3f}'} r={radius_km}km",
                area=area or f"{final_lat},{final_lng}",
                size_min=pack_spec.size_min, size_max=pack_spec.size_max,
                score_threshold=70, status="running",
            )
            s.add(campaign)
            await s.flush()

            stats = await full_pipeline(
                s, campaign_id=campaign.id,
                lat=final_lat, lng=final_lng,
                radius_km=radius_km, pack=pack_spec,
                limit=limit, categories=filters,
            )
            campaign.status = "completed"
    except Exception as e:
        logger.warning("campaign_run.error", error=str(e))
        return templates.TemplateResponse(
            request, "campaign_result.html",
            {"stats": {"source_records": 0, "businesses_created": 0, "businesses_merged": 0,
                       "evidence_events": 0, "scored": 0, "class_mix": {}},
             "trade": trade, "area": area, "radius_km": radius_km,
             "lat": final_lat, "lng": final_lng, "error": str(e)},
        )

    return templates.TemplateResponse(
        request, "campaign_result.html",
        {"stats": stats, "trade": trade, "area": area, "radius_km": radius_km,
         "lat": final_lat, "lng": final_lng},
    )


@app.get("/map", response_class=HTMLResponse)
async def map_targeting(
    request: Request,
    lat: float | None = None,
    lng: float | None = None,
    radius_km: float = 10.0,
) -> HTMLResponse:
    results = []
    if lat is not None and lng is not None:
        try:
            from leadbeast.geo.radius import businesses_in_radius
            async with session_scope() as s:
                results = await businesses_in_radius(
                    s, lat=lat, lng=lng, radius_km=radius_km, limit=200
                )
        except Exception as e:
            logger.warning("map.radius_error", error=str(e))
    from leadbeast.sources.trades import known_trades
    return templates.TemplateResponse(
        request, "map_targeting.html",
        {"lat": lat, "lng": lng, "radius_km": radius_km,
         "results": results, "trades": known_trades(), "area": None},
    )


@app.get("/map/businesses")
async def map_businesses(
    lat: float, lng: float, radius_km: float = 10.0
) -> JSONResponse:
    from leadbeast.geo.radius import businesses_in_radius
    try:
        async with session_scope() as s:
            rows = await businesses_in_radius(
                s, lat=lat, lng=lng, radius_km=radius_km, limit=500
            )
        for r in rows:
            r["id"] = str(r["id"])
            r["distance_m"] = int(r["distance_m"])
        return JSONResponse({"count": len(rows), "results": rows})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.get("/geocode")
async def geocode_endpoint(q: str) -> JSONResponse:
    """Address-string geocode — Google Places first, Nominatim fallback.

    Google resolves international addresses (e.g. 'Gulberg 3, Lahore') that
    Nominatim struggles with. The autocomplete UI uses /places/autocomplete
    directly, but older callers (map's Find button, campaign discover) still
    hit /geocode, so we route through Places here too.
    """
    import httpx
    settings = get_settings()
    key = settings.google_places_api_key.get_secret_value() if hasattr(settings, "google_places_api_key") else ""
    if key and len(q) >= 2:
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                r = await client.get(
                    "https://maps.googleapis.com/maps/api/geocode/json",
                    params={"address": q, "key": key},
                )
                data = r.json()
                results = data.get("results") or []
                if results:
                    top = results[0]
                    loc = (top.get("geometry") or {}).get("location") or {}
                    if loc:
                        return JSONResponse({
                            "found": True,
                            "lat": loc["lat"], "lng": loc["lng"],
                            "label": top.get("formatted_address", q),
                            "confidence": "high",
                            "source": "google",
                        })
        except Exception as e:
            logger.warning("geocode.google_failed", error=str(e))

    # Nominatim fallback
    from leadbeast.geo.geocoder import geocode
    g = await geocode(q)
    if g is None:
        return JSONResponse({"found": False})
    return JSONResponse({
        "found": True, "lat": g.lat, "lng": g.lng,
        "label": g.label, "confidence": g.confidence, "source": "osm",
    })


@app.get("/places/autocomplete")
async def places_autocomplete(q: str) -> JSONResponse:
    """Google Places Autocomplete when the key is set, Nominatim search fallback otherwise.

    Returns up to 5 predictions with (label, place_id, source).
    """
    settings = get_settings()
    key = settings.google_places_api_key.get_secret_value() if hasattr(settings, "google_places_api_key") else ""
    if key and len(q) >= 2:
        import httpx
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get(
                    "https://maps.googleapis.com/maps/api/place/autocomplete/json",
                    params={"input": q, "types": "geocode", "key": key},
                )
                data = r.json()
                predictions = [{
                    "label": p["description"],
                    "place_id": p["place_id"],
                    "source": "google",
                } for p in data.get("predictions", [])[:5]]
                if predictions:
                    return JSONResponse({"predictions": predictions})
        except Exception as e:
            logger.warning("places.autocomplete_failed", error=str(e))
    # Fallback: Nominatim multi-result
    try:
        import httpx
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": q, "format": "json", "limit": 5, "addressdetails": 0},
                headers={"User-Agent": "LeadBeastBot/1.0 (contact)"},
            )
            rows = r.json()
            predictions = [{
                "label": row.get("display_name", ""),
                "place_id": row.get("osm_id", ""),
                "lat": float(row["lat"]), "lng": float(row["lon"]),
                "source": "osm",
            } for row in rows[:5]]
            return JSONResponse({"predictions": predictions})
    except Exception as e:
        return JSONResponse({"predictions": [], "error": str(e)})


@app.post("/map/areas", response_class=JSONResponse)
async def map_save_area(
    label: str = Form(...),
    lat: float = Form(...),
    lng: float = Form(...),
    radius_km: float = Form(5.0),
) -> JSONResponse:
    """Save a map-pinned circle as a reusable MapArea row."""
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import MapArea
    try:
        if not (1.0 <= radius_km <= 50.0):
            return JSONResponse({"ok": False, "error": "radius must be 1..50"}, status_code=400)
        async with session_scope() as s:
            area = MapArea(id=new_id(), label=label.strip(), lat=float(lat), lng=float(lng), radius_km=radius_km)
            s.add(area); await s.flush()
            return JSONResponse({"ok": True, "id": str(area.id)})
    except Exception as e:
        logger.warning("map.save_area_error", error=str(e))
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@app.post("/map/save-watch", response_class=JSONResponse)
async def map_save_watch(
    label: str = Form(...),
    lat: float = Form(...),
    lng: float = Form(...),
    radius_km: float = Form(5.0),
    min_pressure: int = Form(60),
    rising_only: str = Form(""),
) -> JSONResponse:
    """Save a map pin as a MapArea + create a PanicWatch scoped to it."""
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import MapArea, PanicWatch
    try:
        async with session_scope() as s:
            area = MapArea(id=new_id(), label=label.strip(), lat=float(lat), lng=float(lng), radius_km=radius_km)
            s.add(area); await s.flush()
            watch = PanicWatch(
                id=new_id(),
                name=f"{label} — map watch",
                enabled=True,
                rule={
                    "areas": [label.strip()],
                    "min_pressure": int(min_pressure),
                    "rising_only": bool(rising_only),
                    "map_area_id": str(area.id),
                },
                style="instant",
                map_area_id=area.id,
            )
            s.add(watch); await s.flush()
            return JSONResponse({"ok": True, "area_id": str(area.id), "watch_id": str(watch.id)})
    except Exception as e:
        logger.warning("map.save_watch_error", error=str(e))
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@app.get("/prospects", response_class=HTMLResponse)
async def prospects_upload_page(request: Request, uploaded: str = "") -> HTMLResponse:
    from sqlalchemy import select as _select
    from leadbeast.core.models import ProspectListUpload
    uploads: list[dict] = []
    try:
        async with session_scope() as s:
            try:
                rows = (await s.execute(
                    _select(ProspectListUpload).order_by(ProspectListUpload.created_at.desc()).limit(20)
                )).scalars().all()
                uploads = [{
                    "id": str(u.id), "label": u.label,
                    "total_rows": u.total_rows, "created_at": u.created_at,
                } for u in rows]
            except Exception:
                uploads = []
    except Exception as e:
        logger.warning("prospects.list_error", error=str(e))
    return templates.TemplateResponse(
        request, "prospects_upload.html",
        {"uploads": uploads, "just_uploaded": bool(uploaded)},
    )


@app.post("/prospects/upload", response_class=HTMLResponse)
async def prospects_upload(
    request: Request,
    csv: UploadFile = File(...),
    list_label: str = Form(""),
) -> HTMLResponse:
    import csv as _csv
    import io
    from fastapi.responses import RedirectResponse
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import ProspectListRow, ProspectListUpload

    created = 0
    skipped = 0
    try:
        raw = (await csv.read()).decode("utf-8", errors="replace")
        reader = _csv.DictReader(io.StringIO(raw))
        async with session_scope() as s:
            upload = ProspectListUpload(
                id=new_id(),
                label=(list_label or csv.filename or "untitled").strip(),
                total_rows=0,
                created_at=now(),
            )
            s.add(upload)
            await s.flush()
            for row in reader:
                name = (row.get("name") or row.get("Name") or "").strip()
                if not name:
                    skipped += 1
                    continue
                s.add(ProspectListRow(
                    id=new_id(),
                    upload_id=upload.id,
                    name=name,
                    phone=(row.get("phone") or row.get("Phone") or None),
                    website=(row.get("website") or row.get("Website") or None),
                    city=(row.get("city") or row.get("City") or None),
                    state=(row.get("state") or row.get("State") or None),
                    trade=(row.get("trade") or row.get("Trade") or None),
                    status="pending",
                ))
                created += 1
            upload.total_rows = created
            upload_id_str = str(upload.id)
        logger.info("prospects.uploaded", label=list_label, created=created, skipped=skipped)

        # Enqueue the pipeline-bridge task so rows get enriched + scored.
        try:
            from leadbeast.jobs.app import import_prospect_upload_task, procrastinate_app
            async with procrastinate_app.open_async():
                await import_prospect_upload_task.defer_async(upload_id=upload_id_str)
            logger.info("prospects.enqueued", upload_id=upload_id_str)
        except Exception as enq_err:
            logger.warning("prospects.enqueue_failed", error=str(enq_err))
    except Exception as e:
        logger.warning("prospects.upload_error", error=str(e))
    return RedirectResponse("/prospects?uploaded=1", status_code=303)  # type: ignore[return-value]


@app.get("/skill-profiles", response_class=HTMLResponse)
async def skill_profiles_page(request: Request) -> HTMLResponse:
    from sqlalchemy import select as _select
    from leadbeast.core.models import SkillProfile
    try:
        async with session_scope() as s:
            rows = (await s.execute(
                _select(SkillProfile).where(SkillProfile.archived_at.is_(None))
                .order_by(SkillProfile.created_at.desc()).limit(100)
            )).scalars().all()
            profiles = [{
                "id": str(p.id), "label": p.label,
                "keywords": p.keywords or [], "look_for": p.look_for or [],
                "sources_enabled": p.sources_enabled or [],
                "created_at": p.created_at,
            } for p in rows]
    except Exception as e:
        logger.warning("skill_profiles.error", error=str(e))
        profiles = []
    return templates.TemplateResponse(request, "skill_profiles.html", {"profiles": profiles})


@app.get("/skill-profiles/new", response_class=HTMLResponse)
async def skill_profiles_new(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "skill_profile_new.html", {})


@app.get("/skill-profiles/{profile_id}", response_class=HTMLResponse)
async def skill_profile_detail(request: Request, profile_id: str) -> HTMLResponse:
    from leadbeast.api.skill_matcher import businesses_matching_profile
    from leadbeast.core.models import SkillProfile as _SP
    profile_data: dict | None = None
    matches: list[dict] = []
    try:
        pid = UUID(profile_id)
        async with session_scope() as s:
            p = await s.get(_SP, pid)
            if p is None:
                return HTMLResponse("Skill profile not found", status_code=404)
            profile_data = {
                "id": str(p.id), "label": p.label,
                "keywords": p.keywords or [], "look_for": p.look_for or [],
                "sources_enabled": p.sources_enabled or [],
                "created_at": p.created_at,
            }
            matches = await businesses_matching_profile(s, profile_id=pid, limit=50)
    except Exception as e:
        logger.warning("skill_profile_detail.error", error=str(e))
        return HTMLResponse(f"Error: {e}", status_code=500)
    return templates.TemplateResponse(
        request, "skill_profile_detail.html",
        {"profile": profile_data, "matches": matches},
    )


@app.post("/skill-profiles", response_class=HTMLResponse)
async def skill_profiles_create(
    request: Request,
    label: str = Form(...),
    keywords: str = Form(""),
    look_for: str = Form(""),
    sources_enabled: str = Form(""),
) -> HTMLResponse:
    from fastapi.responses import RedirectResponse
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import SkillProfile
    try:
        kw = [k.strip() for k in keywords.split(",") if k.strip()]
        lf = [k.strip() for k in look_for.split(",") if k.strip()]
        src = [k.strip() for k in sources_enabled.split(",") if k.strip()]
        async with session_scope() as s:
            s.add(SkillProfile(
                id=new_id(), owner_id="web_user",
                label=label.strip(), keywords=kw, look_for=lf,
                sources_enabled=src,
            ))
    except Exception as e:
        logger.warning("skill_profile_create.error", error=str(e))
    return RedirectResponse("/skill-profiles", status_code=303)  # type: ignore[return-value]


@app.post("/customers", response_class=HTMLResponse)
async def customers_create(
    request: Request,
    name: str = Form(...),
    status: str = Form("active"),
    monthly_fee: float = Form(0.0),
    notes: str = Form(""),
) -> HTMLResponse:
    """Clients CRUD — add a row from the Clients screen (v1.4 §7.5)."""
    from fastapi.responses import RedirectResponse
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import Business as _Business, CustomerRecord
    try:
        async with session_scope() as s:
            biz = _Business(id=new_id(), canonical_name=name.strip(), status="won")
            s.add(biz); await s.flush()
            s.add(CustomerRecord(
                id=new_id(),
                business_id=biz.id,
                status=status if status in ("active", "inactive", "new_customer") else "active",
                monthly_fee=monthly_fee if monthly_fee > 0 else None,
                notes=notes or None,
            ))
    except Exception as e:
        logger.warning("customers_create.error", error=str(e))
    return RedirectResponse("/customers", status_code=303)  # type: ignore[return-value]


@app.post("/customers/{customer_id}/edit", response_class=HTMLResponse)
async def customers_edit(
    request: Request, customer_id: str,
    status: str = Form(...), monthly_fee: float = Form(0.0), notes: str = Form(""),
) -> HTMLResponse:
    from fastapi.responses import RedirectResponse
    from leadbeast.core.models import CustomerRecord
    try:
        async with session_scope() as s:
            c = await s.get(CustomerRecord, UUID(customer_id))
            if c:
                if status in ("active", "inactive", "new_customer"):
                    c.status = status
                if monthly_fee > 0:
                    c.monthly_fee = monthly_fee
                if notes:
                    c.notes = notes
    except Exception as e:
        logger.warning("customers_edit.error", error=str(e))
    return RedirectResponse("/customers", status_code=303)  # type: ignore[return-value]


@app.post("/customers/{customer_id}/delete", response_class=HTMLResponse)
async def customers_delete(request: Request, customer_id: str) -> HTMLResponse:
    from fastapi.responses import RedirectResponse
    from sqlalchemy import delete as _delete
    from leadbeast.core.models import CustomerRecord
    try:
        async with session_scope() as s:
            await s.execute(_delete(CustomerRecord).where(CustomerRecord.id == UUID(customer_id)))
    except Exception as e:
        logger.warning("customers_delete.error", error=str(e))
    return RedirectResponse("/customers", status_code=303)  # type: ignore[return-value]


@app.post("/dnc", response_class=HTMLResponse)
async def dnc_add(
    request: Request,
    kind: str = Form(...),   # phone | email | domain
    value: str = Form(...),
    reason: str = Form("operator_added"),
) -> HTMLResponse:
    """Clients-screen DNC panel (v1.4 §3.5)."""
    import hashlib as _h
    from fastapi.responses import RedirectResponse
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import Suppression as _Supp
    if kind not in ("phone", "email", "domain"):
        return HTMLResponse("bad kind", status_code=400)
    try:
        async with session_scope() as s:
            s.add(_Supp(
                id=new_id(), kind=kind,
                value_hash=_h.sha256(value.strip().encode()).hexdigest(),
                reason=reason, source="clients_panel",
            ))
    except Exception as e:
        logger.warning("dnc_add.error", error=str(e))
    return RedirectResponse("/customers", status_code=303)  # type: ignore[return-value]


@app.post("/watches/{watch_id}/edit", response_class=HTMLResponse)
async def watch_edit(
    request: Request, watch_id: str,
    name: str = Form(""), min_pressure: int = Form(60),
    rising_only: str = Form(""), enabled: str = Form("on"),
) -> HTMLResponse:
    from fastapi.responses import RedirectResponse
    from leadbeast.core.models import PanicWatch
    try:
        async with session_scope() as s:
            w = await s.get(PanicWatch, UUID(watch_id))
            if w:
                if name: w.name = name.strip()
                w.enabled = bool(enabled)
                rule = dict(w.rule or {})
                rule["min_pressure"] = int(min_pressure)
                rule["rising_only"] = bool(rising_only)
                w.rule = rule
    except Exception as e:
        logger.warning("watch_edit.error", error=str(e))
    return RedirectResponse("/alerts", status_code=303)  # type: ignore[return-value]


@app.post("/watches/{watch_id}/delete", response_class=HTMLResponse)
async def watch_delete(request: Request, watch_id: str) -> HTMLResponse:
    from fastapi.responses import RedirectResponse
    from sqlalchemy import delete as _delete
    from leadbeast.core.models import PanicWatch
    try:
        async with session_scope() as s:
            await s.execute(_delete(PanicWatch).where(PanicWatch.id == UUID(watch_id)))
    except Exception as e:
        logger.warning("watch_delete.error", error=str(e))
    return RedirectResponse("/alerts", status_code=303)  # type: ignore[return-value]


@app.post("/watches/{watch_id}/toggle", response_class=HTMLResponse)
async def watch_toggle(request: Request, watch_id: str) -> HTMLResponse:
    from fastapi.responses import RedirectResponse
    from leadbeast.core.models import PanicWatch
    try:
        async with session_scope() as s:
            w = await s.get(PanicWatch, UUID(watch_id))
            if w: w.enabled = not w.enabled
    except Exception as e:
        logger.warning("watch_toggle.error", error=str(e))
    return RedirectResponse("/alerts", status_code=303)  # type: ignore[return-value]


@app.post("/sources/{source_id}/toggle", response_class=JSONResponse)
async def source_toggle(source_id: str) -> JSONResponse:
    """v1.4 §7.7 — toggle automation_allowed for a source adapter (Free)."""
    from sqlalchemy import update as _update
    from leadbeast.core.models import SourceRegistry
    try:
        async with session_scope() as s:
            reg = await s.get(SourceRegistry, source_id)
            if reg is None:
                return JSONResponse({"ok": False, "error": "not_found"}, status_code=404)
            reg.automation_allowed = not reg.automation_allowed
            return JSONResponse({"ok": True, "enabled": reg.automation_allowed})
    except Exception as e:
        logger.warning("source_toggle.error", error=str(e))
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@app.get("/customers", response_class=HTMLResponse)
async def customers_page(request: Request, status: str = "") -> HTMLResponse:
    """Customer directory (M11) — won leads tracked here, plus DNC panel."""
    from sqlalchemy import select as _select
    from leadbeast.core.models import CustomerRecord, Business as _Business, Suppression as _Supp
    rows: list[dict] = []
    dnc_rows: list[dict] = []
    try:
        async with session_scope() as s:
            try:
                q = _select(CustomerRecord, _Business).join(_Business, CustomerRecord.business_id == _Business.id).limit(400)
                res = (await s.execute(q)).all()
                for c, biz in res:
                    rows.append({
                        "id": str(c.id),
                        "business_id": str(c.business_id),
                        "name": biz.canonical_name if biz else str(c.business_id)[:8] + "…",
                        "city": (biz.address or {}).get("city") if biz and biz.address else None,
                        "status": c.status,
                        "monthly_fee": c.monthly_fee,
                        "started_at": c.started_at,
                        "notes": c.notes or "",
                    })
            except Exception:
                rows = []
            try:
                dq = (await s.execute(_select(_Supp).order_by(_Supp.added_at.desc()).limit(200))).scalars().all()
                for d in dq:
                    dnc_rows.append({
                        "id": str(d.id),
                        "kind": d.kind,
                        "value_hash": d.value_hash,
                        "reason": d.reason,
                        "source": d.source,
                        "added_at": d.added_at,
                    })
            except Exception:
                dnc_rows = []
    except Exception as e:
        logger.warning("customers.error", error=str(e))
    # Apply status filter if provided
    filter_status = status if status in ("active", "inactive", "new_customer") else ""
    filtered = [r for r in rows if r["status"] == filter_status] if filter_status else rows
    counts = {
        "all": len(rows),
        "active": sum(1 for r in rows if r["status"] == "active"),
        "inactive": sum(1 for r in rows if r["status"] == "inactive"),
        "new_customer": sum(1 for r in rows if r["status"] == "new_customer"),
    }
    return templates.TemplateResponse(request, "customers.html", {
        "rows": filtered, "all_rows": rows, "counts": counts,
        "active_status": filter_status, "dnc_rows": dnc_rows,
    })


@app.post("/dnc/{dnc_id}/delete", response_class=HTMLResponse)
async def dnc_delete(request: Request, dnc_id: str) -> HTMLResponse:
    """Remove an entry from the do-not-contact list."""
    from fastapi.responses import RedirectResponse
    from sqlalchemy import delete as _delete
    from leadbeast.core.models import Suppression as _Supp
    try:
        async with session_scope() as s:
            await s.execute(_delete(_Supp).where(_Supp.id == UUID(dnc_id)))
    except Exception as e:
        logger.warning("dnc_delete.error", error=str(e))
    return RedirectResponse("/customers", status_code=303)  # type: ignore[return-value]


@app.get("/places/details")
async def places_details(place_id: str) -> JSONResponse:
    """Resolve a Google place_id to lat/lng. Called after the user picks a suggestion."""
    settings = get_settings()
    key = settings.google_places_api_key.get_secret_value() if hasattr(settings, "google_places_api_key") else ""
    if not key:
        return JSONResponse({"found": False, "reason": "no_key"})
    try:
        import httpx
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.get(
                "https://maps.googleapis.com/maps/api/place/details/json",
                params={"place_id": place_id, "fields": "geometry,formatted_address", "key": key},
            )
            data = r.json()
            res = data.get("result", {})
            loc = (res.get("geometry") or {}).get("location") or {}
            if not loc:
                return JSONResponse({"found": False})
            return JSONResponse({
                "found": True,
                "lat": loc["lat"], "lng": loc["lng"],
                "label": res.get("formatted_address", ""),
            })
    except Exception as e:
        return JSONResponse({"found": False, "error": str(e)})


@app.get("/market", response_class=HTMLResponse)
async def market(request: Request) -> HTMLResponse:
    from leadbeast.market.views import market_stats, signal_precision
    try:
        async with session_scope() as s:
            stats = await market_stats(s)
            precisions = await signal_precision(s)
    except Exception as e:
        logger.warning("market.db_error", error=str(e))
        stats, precisions = None, []
    return templates.TemplateResponse(
        request, "market_and_learning.html",
        {"stats": stats, "precisions": precisions},
    )


@app.get("/alerts", response_class=HTMLResponse)
async def alerts(request: Request) -> HTMLResponse:
    from leadbeast.api.alerts import alerts_page_data
    try:
        async with session_scope() as s:
            data = await alerts_page_data(s)
    except Exception as e:
        logger.warning("alerts.db_error", error=str(e))
        data = {
            "active_watches": 0, "paused_watches": 0, "alerts_today": 0,
            "awaiting": 0, "inbox": [], "watches": [], "channels": [],
        }
    return templates.TemplateResponse(request, "panic_alerts.html", data)


@app.get("/api/queue-status", response_class=JSONResponse)
async def queue_status() -> JSONResponse:
    """Procrastinate queue depth + ETA so the UI can show real progress.

    Returns todo/doing/succeeded/failed counts, avg seconds per recently-
    completed job, and an eta_seconds estimate for the backlog to drain.
    The Opportunities page polls this and renders "Scoring 10 in flight,
    69 waiting · ETA ~3m" so the operator knows roughly when it'll be done.
    """
    from sqlalchemy import text
    try:
        async with session_scope() as s:
            rows = (await s.execute(text(
                "SELECT status, count(*) FROM procrastinate_jobs "
                "WHERE task_name IN ('process_business','process_campaign','discover_campaign') "
                "GROUP BY status"
            ))).all()
            counts = {status: int(n) for status, n in rows}
            # Average seconds/job over the last 100 completions. Fallback 20s
            # if nothing's finished yet (reasonable mid-range for our mix).
            avg_row = (await s.execute(text(
                "SELECT COALESCE(AVG(EXTRACT(EPOCH FROM (max_at - scheduled_at))), 0) "
                "FROM ("
                "  SELECT scheduled_at, (SELECT MAX(at) FROM procrastinate_events "
                "         WHERE job_id = j.id AND type = 'succeeded') AS max_at "
                "  FROM procrastinate_jobs j "
                "  WHERE j.status = 'succeeded' "
                "    AND j.task_name IN ('process_business','process_campaign','discover_campaign') "
                "  ORDER BY j.id DESC LIMIT 100"
                ") t WHERE max_at IS NOT NULL"
            ))).scalar()
            avg_seconds = float(avg_row) if avg_row else 20.0
            if avg_seconds <= 0 or avg_seconds > 600:
                avg_seconds = 20.0
    except Exception as e:
        logger.warning("queue_status.error", error=str(e))
        counts = {}
        avg_seconds = 20.0
    todo = counts.get("todo", 0)
    doing = counts.get("doing", 0)
    # Worker runs at concurrency=8, so divide remaining work by 8
    eta_seconds = int(((todo + doing) * avg_seconds) / 8)
    return JSONResponse({
        "todo": todo,
        "doing": doing,
        "succeeded": counts.get("succeeded", 0),
        "failed": counts.get("failed", 0),
        "avg_seconds_per_job": round(avg_seconds, 1),
        "eta_seconds": eta_seconds,
    })


@app.get("/alerts/count", response_class=HTMLResponse)
async def alerts_count() -> HTMLResponse:
    """HTMX polling endpoint for the sidebar badge."""
    from sqlalchemy import func, select
    from leadbeast.core.models import PanicAlert
    try:
        async with session_scope() as s:
            n = (await s.execute(
                select(func.count()).select_from(PanicAlert)
                .where(PanicAlert.status.in_(["pending", "held"]))
            )).scalar() or 0
    except Exception:
        n = 0
    return HTMLResponse(str(n))


@app.get("/watches/new", response_class=HTMLResponse)
async def watch_new(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "watch_new.html", {})


@app.post("/watches/create", response_class=HTMLResponse)
async def watch_create(
    request: Request,
    name: str = Form(...),
    industries: str = Form(""),
    areas: str = Form(""),
    aspects: str = Form(""),
    min_pressure: int = Form(60),
    rising_only: str = Form(""),
    min_class: str = Form("B"),
) -> HTMLResponse:
    from leadbeast.api.alerts import create_watch
    industries_l = [s.strip() for s in industries.split(",") if s.strip()]
    areas_l = [s.strip() for s in areas.split(",") if s.strip()]
    aspects_l = [s.strip() for s in aspects.split(",") if s.strip()]
    try:
        async with session_scope() as s:
            await create_watch(
                s, name=name, industries=industries_l, areas=areas_l, aspects=aspects_l,
                min_pressure=min_pressure, rising_only=bool(rising_only),
                min_class=min_class,
            )
    except Exception as e:
        logger.warning("watch_create.error", error=str(e))
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/alerts", status_code=303)  # type: ignore[return-value]


@app.post("/opportunities/{business_id}/hide", response_class=HTMLResponse)
async def opportunity_hide(
    request: Request, business_id: str,
    reason: str = Form(...),
) -> HTMLResponse:
    """v1.4 §7.1 — hide a lead from Opportunities with a reason."""
    from fastapi.responses import RedirectResponse
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import OpportunityHide as _OH
    if reason not in ("not_a_fit", "already_client", "duplicate"):
        return HTMLResponse("bad reason", status_code=400)
    try:
        async with session_scope() as s:
            s.add(_OH(id=new_id(), business_id=UUID(business_id), reason=reason))
    except Exception as e:
        logger.warning("hide.error", error=str(e))
    return RedirectResponse(request.headers.get("referer") or "/opportunities", status_code=303)  # type: ignore[return-value]


@app.post("/opportunities/{business_id}/restore", response_class=HTMLResponse)
async def opportunity_restore(request: Request, business_id: str) -> HTMLResponse:
    """v1.4 §7.1 — restore a previously hidden lead."""
    from fastapi.responses import RedirectResponse
    from sqlalchemy import update as _update
    from leadbeast.core.models import OpportunityHide as _OH
    try:
        async with session_scope() as s:
            await s.execute(
                _update(_OH).where(
                    _OH.business_id == UUID(business_id),
                    _OH.restored_at.is_(None),
                ).values(restored_at=now())
            )
    except Exception as e:
        logger.warning("restore.error", error=str(e))
    return RedirectResponse(request.headers.get("referer") or "/opportunities?view=hidden", status_code=303)  # type: ignore[return-value]


@app.post("/business/{business_id}/handoff", response_class=HTMLResponse)
async def business_handoff(
    request: Request, business_id: str,
) -> HTMLResponse:
    """v1.4 §7.2 — single hand-off approval. Checks DNC, pushes to EspoCRM
    with the CSV export file as backup."""
    from fastapi.responses import RedirectResponse
    from sqlalchemy import select as _select
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import (
        Business as _Business, Handoff as _Handoff, OutreachDraftModel,
        Suppression as _Supp,
    )
    bid = UUID(business_id)
    status = "queued"
    error: str | None = None
    try:
        async with session_scope() as s:
            biz = await s.get(_Business, bid)
            if biz is None:
                return HTMLResponse("business not found", status_code=404)

            # Do-not-contact check (phone / email / domain)
            candidates: list[tuple[str, str]] = []
            if biz.phone_e164:
                candidates.append(("phone", biz.phone_e164))
            if biz.domain:
                candidates.append(("domain", biz.domain))
            if candidates:
                dnc_hit = (await s.execute(
                    _select(_Supp).where(_Supp.kind.in_([k for k, _ in candidates]))
                )).scalars().first()
                if dnc_hit:
                    status = "failed"
                    error = f"do-not-contact match: {dnc_hit.kind}"

            if status != "failed":
                # Push to EspoCRM if API key is set, else fall back to export file.
                settings = get_settings()
                espo_key = settings.espocrm_api_key.get_secret_value() if hasattr(settings, "espocrm_api_key") else ""
                draft = (await s.execute(
                    _select(OutreachDraftModel).where(OutreachDraftModel.business_id == bid)
                    .order_by(OutreachDraftModel.created_at.desc()).limit(1)
                )).scalar_one_or_none()
                crm_id = None
                if espo_key:
                    try:
                        from leadbeast.crm.espo import EspoCrmAdapter
                        from leadbeast.domain.business import Business as _BizDom
                        biz_dom = _BizDom(
                            id=biz.id, canonical_name=biz.canonical_name,
                            phone_e164=biz.phone_e164, domain=biz.domain,
                            address=biz.address, trade=biz.trade,
                            size_band=biz.size_band or "unknown",
                            operating_style=biz.operating_style or "unknown",
                            status=biz.status,
                        )
                        crm_id = await EspoCrmAdapter().push_approved_draft(
                            business=biz_dom,
                            draft_body=draft.body if draft else "",
                            draft_subject=draft.subject if draft else None,
                            contact=None, score=0.0, cls="?",
                        )
                        status = "sent" if crm_id else "failed"
                        if not crm_id:
                            error = "EspoCRM returned no id"
                    except Exception as e:
                        status = "failed"; error = str(e)
                else:
                    status = "queued"  # export file backup
                # Mark draft approved either way
                if draft is not None:
                    draft.status = "approved"
                s.add(_Handoff(
                    id=new_id(), business_id=bid,
                    target="espocrm" if crm_id else "file",
                    status=status, external_id=crm_id, error=error,
                ))
    except Exception as e:
        logger.warning("handoff.error", error=str(e))
    return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]


@app.post("/business/{business_id}/reply", response_class=HTMLResponse)
async def business_reply(
    request: Request, business_id: str,
    label: str = Form(...),
    note: str = Form(""),
) -> HTMLResponse:
    """v1.4 §7.2 — record a reply label. 'unsubscribe' adds DNC immediately."""
    from fastapi.responses import RedirectResponse
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import (
        Business as _Business, ReplyEvent as _RE, Suppression as _Supp,
    )
    bid = UUID(business_id)
    allowed = {"interested", "not_now", "wrong_person", "unsubscribe"}
    if label not in allowed:
        return HTMLResponse("bad label", status_code=400)
    try:
        async with session_scope() as s:
            s.add(_RE(id=new_id(), business_id=bid, label=label, note=note or None))
            if label == "unsubscribe":
                biz = await s.get(_Business, bid)
                if biz:
                    # Suppress any identifiers we have
                    import hashlib as _h
                    for kind, val in (("phone", biz.phone_e164),
                                      ("domain", biz.domain)):
                        if val:
                            s.add(_Supp(
                                id=new_id(), kind=kind,
                                value_hash=_h.sha256(val.encode()).hexdigest(),
                                reason="unsubscribe_by_owner",
                                source="reply",
                            ))
    except Exception as e:
        logger.warning("reply.error", error=str(e))
    return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]


@app.post("/alerts/{alert_id}/feedback", response_class=JSONResponse)
async def alerts_feedback(alert_id: str, kind: str = Form(...)) -> JSONResponse:
    """Record 'not_a_fit' or 'snooze' feedback for a Panic alert."""
    from leadbeast.core.models import AlertFeedback
    if kind not in ("not_a_fit", "snooze", "mute_watch", "acted"):
        return JSONResponse({"ok": False, "error": "bad_kind"}, status_code=400)
    try:
        async with session_scope() as s:
            s.add(AlertFeedback(alert_id=UUID(alert_id), kind=kind))
        return JSONResponse({"ok": True, "kind": kind})
    except Exception as e:
        logger.warning("alerts.feedback_error", error=str(e))
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@app.post("/business/{business_id}/won", response_class=HTMLResponse)
async def business_mark_won(
    request: Request, business_id: str,
    monthly_fee: float = Form(0.0),
    notes: str = Form(""),
) -> HTMLResponse:
    """Mark a business as a won customer — writes Outcome + CustomerRecord rows."""
    from fastapi.responses import RedirectResponse
    from sqlalchemy import select as _select
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import (
        Campaign as _Camp, CustomerRecord, Outcome as _Out, ScoreSnapshot as _Snap,
    )
    try:
        biz_uuid = UUID(business_id)
        async with session_scope() as s:
            snap = (await s.execute(
                _select(_Snap).where(_Snap.business_id == biz_uuid)
                .order_by(_Snap.created_at.desc()).limit(1)
            )).scalar_one_or_none()
            if snap is None:
                return HTMLResponse("Score this business first before marking won", status_code=400)
            s.add(_Out(
                business_id=biz_uuid,
                campaign_id=snap.campaign_id,
                result="won",
                reason_code="operator_marked",
                value_cents=int(monthly_fee * 100),
            ))
            # Upsert the CustomerRecord (business_id is unique)
            existing = (await s.execute(
                _select(CustomerRecord).where(CustomerRecord.business_id == biz_uuid)
            )).scalar_one_or_none()
            if existing is None:
                camp = await s.get(_Camp, snap.campaign_id)
                s.add(CustomerRecord(
                    id=new_id(),
                    business_id=biz_uuid,
                    offer_id=camp.offer_id if camp else None,
                    status="active",
                    monthly_fee=monthly_fee if monthly_fee > 0 else None,
                    notes=notes or None,
                ))
    except Exception as e:
        logger.warning("business_won.error", error=str(e))
        return HTMLResponse(f"Error: {e}", status_code=500)
    return RedirectResponse(f"/business/{business_id}", status_code=303)  # type: ignore[return-value]


@app.post("/alerts/evaluate", response_class=JSONResponse)
async def alerts_evaluate() -> JSONResponse:
    """Manually trigger watch evaluation (useful for a cron-less deployment)."""
    from leadbeast.alerts.evaluator import evaluate_all_watches
    try:
        async with session_scope() as s:
            stats = await evaluate_all_watches(s)
        return JSONResponse(stats)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.get("/sources-stats", response_class=JSONResponse)
async def sources_stats() -> JSONResponse:
    """Numbers for /sources: per-source record counts + per-connector cost."""
    from sqlalchemy import func, select as _select
    from leadbeast.core.models import SourceRecord as _SR, CostLedger as _Cost
    out = {}
    try:
        async with session_scope() as s:
            # Per-source record counts
            rows = (await s.execute(
                _select(_SR.source, func.count(_SR.id)).group_by(_SR.source)
            )).all()
            out["records_by_source"] = {src: int(n) for src, n in rows}
            # Cost by connector (if tracked)
            try:
                cost_rows = (await s.execute(
                    _select(_Cost.connector, func.sum(_Cost.cents))
                    .group_by(_Cost.connector)
                )).all()
                out["cost_cents_by_connector"] = {c: int(n or 0) for c, n in cost_rows}
            except Exception:
                out["cost_cents_by_connector"] = {}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)
    return JSONResponse(out)


@app.get("/sources", response_class=HTMLResponse)
async def sources(request: Request) -> HTMLResponse:
    from sqlalchemy import func, select as _select
    from leadbeast.core.models import SourceRecord as _SR, SourceRegistry as _SReg
    rows: list[dict] = []
    totals: dict = {"records": 0, "sources_used": 0, "registry_total": 0}
    try:
        async with session_scope() as s:
            # Live per-source counts from source_record
            live = (await s.execute(
                _select(_SR.source, func.count(_SR.id)).group_by(_SR.source)
            )).all()
            live_map = {src: int(n) for src, n in live}
            # Pull all registry rows (47 seed rows) and annotate with live counts
            try:
                regs = (await s.execute(_select(_SReg).order_by(_SReg.source_id))).scalars().all()
                for r in regs:
                    cats = ", ".join(r.categories or [])[:40] or "—"
                    rows.append({
                        "sid": r.source_id,
                        "name": r.name,
                        "category": cats,
                        "mode": r.access_mode,
                        "automation_allowed": r.automation_allowed,
                        "records": live_map.get(r.source_id, 0),
                        "status": "live" if live_map.get(r.source_id, 0) > 0 else r.access_mode,
                    })
                totals["registry_total"] = len(regs)
            except Exception:
                for src, n in live_map.items():
                    rows.append({"sid": src, "name": src, "category": "—",
                                 "mode": "live", "automation_allowed": True,
                                 "records": n, "status": "live"})
            totals["records"] = sum(live_map.values())
            totals["sources_used"] = len([v for v in live_map.values() if v > 0])
    except Exception as e:
        logger.warning("sources.error", error=str(e))
    return templates.TemplateResponse(
        request, "sources_cost_accuracy.html",
        {"rows": rows, "totals": totals},
    )


@app.get("/dialer", response_class=HTMLResponse)
async def dialer_page(
    request: Request,
    include_lower: str = "",
) -> HTMLResponse:
    """Dialer queue. Pass ?include_lower=on to pull in C + D class leads."""
    from leadbeast.api.dialer import dialer_counts, dialer_queue
    include_lower_bool = bool(include_lower)
    try:
        async with session_scope() as s:
            rows = await dialer_queue(s, include_lower=include_lower_bool)
            counts = await dialer_counts(s)
    except Exception as e:
        logger.warning("dialer.list_error", error=str(e))
        rows, counts = [], {}
    return templates.TemplateResponse(
        request, "dialer_board.html",
        {"rows": rows, "counts": counts, "include_lower": include_lower_bool},
    )


@app.post("/dialer/{business_id}/log", response_class=HTMLResponse)
async def dialer_log_call(
    request: Request, business_id: str,
    outcome: str = Form(...),
    notes: str = Form(""),
    duration_sec: int = Form(0),
) -> HTMLResponse:
    from fastapi.responses import RedirectResponse
    from leadbeast.api.dialer import log_call
    try:
        async with session_scope() as s:
            await log_call(
                s, business_id=UUID(business_id),
                outcome=outcome, notes=notes, duration_sec=duration_sec,
            )
    except Exception as e:
        logger.warning("dialer.log_error", error=str(e))
        return HTMLResponse(f"Error: {e}", status_code=500)
    return RedirectResponse("/dialer", status_code=303)  # type: ignore[return-value]


@app.get("/research", response_class=HTMLResponse)
async def research(request: Request, status: str = "pending") -> HTMLResponse:
    from leadbeast.research.tasks import list_tasks, task_counts
    try:
        async with session_scope() as s:
            tasks = await list_tasks(s, status=status or None)
            counts = await task_counts(s)
    except Exception as e:
        logger.warning("research.list_error", error=str(e))
        tasks, counts = [], {}
    return templates.TemplateResponse(
        request, "research_tasks.html",
        {"tasks": tasks, "counts": counts, "status": status},
    )


@app.get("/research/{task_id}", response_class=HTMLResponse)
async def research_task_page(request: Request, task_id: str) -> HTMLResponse:
    from leadbeast.research.tasks import task_detail
    task = None
    try:
        async with session_scope() as s:
            task = await task_detail(s, task_id=UUID(task_id))
    except Exception as e:
        logger.warning("research.detail_error", error=str(e))
    if task is None:
        return HTMLResponse("Task not found", status_code=404)
    return templates.TemplateResponse(
        request, "research_task_detail.html", {"task": task},
    )


@app.post("/research/{task_id}/submit", response_class=HTMLResponse)
async def research_task_submit(
    request: Request, task_id: str,
    outcome: str = Form(...), value: str = Form(""),
    source_url: str = Form(""), confidence: str = Form("medium"),
) -> HTMLResponse:
    from fastapi.responses import RedirectResponse
    from leadbeast.core.models import ResearchTask as _RT
    from leadbeast.research.tasks import submit_task
    biz_for_reconverge = None
    try:
        async with session_scope() as s:
            await submit_task(
                s, task_id=UUID(task_id), outcome=outcome, value=value,
                source_url=source_url, confidence=confidence,
            )
            # Grab business_id so we can trigger full reconverge AFTER the
            # session commits — submit_task appended a new evidence_event
            # (via feeds_signal in the recipe) that scoring + draft need to
            # pick up.
            t = await s.get(_RT, UUID(task_id))
            if t is not None and t.business_id is not None:
                biz_for_reconverge = t.business_id
    except Exception as e:
        logger.warning("research.submit_error", error=str(e))
        return HTMLResponse(f"Error: {e}", status_code=500)
    if biz_for_reconverge is not None:
        await _trigger_full_reconverge(biz_for_reconverge, triggered_by="research_submit")
    return RedirectResponse(f"/research/{task_id}", status_code=303)  # type: ignore[return-value]


@app.post("/research/autorun", response_class=JSONResponse)
async def research_autorun_batch(limit: int = 50) -> JSONResponse:
    """Run the HTTP-only auto-researcher over `limit` pending tasks.

    Resolves what can be read without a browser (YP, BBB, Indeed, Meta Ad
    Library). Browser-only sources (Yelp/LinkedIn/Facebook) are counted as
    `browser_required` so the operator sees they're still waiting on human
    (or a future Playwright backend).
    """
    from leadbeast.research.autorun import run_batch
    try:
        async with session_scope() as s:
            counts = await run_batch(s, limit=max(1, min(500, int(limit))))
    except Exception as e:
        logger.warning("research.autorun_error", error=str(e))
        return JSONResponse({"error": str(e)}, status_code=500)
    return JSONResponse({"ok": True, "counts": counts})


@app.post("/research/{task_id}/autorun", response_class=JSONResponse)
async def research_autorun_one(task_id: str) -> JSONResponse:
    """Auto-run a single task (debug/retry handle)."""
    from leadbeast.research.autorun import run_one
    try:
        async with session_scope() as s:
            res = await run_one(s, task_id=UUID(task_id))
    except Exception as e:
        logger.warning("research.autorun_one_error", error=str(e))
        return JSONResponse({"error": str(e)}, status_code=500)
    if res is None:
        return JSONResponse({"ok": False, "reason": "skipped_or_browser_required"})
    return JSONResponse({"ok": True, "outcome": res.outcome, "value": res.value,
                          "confidence": res.confidence})


@app.post("/research/autorun-browser", response_class=JSONResponse)
async def research_autorun_browser(limit: int = 20) -> JSONResponse:
    """Run the Playwright auto-researcher over `limit` browser-required tasks.

    Covers Yelp (S02), LinkedIn (S13/S27/S35) and Facebook (S14). One tab at
    a time to stay polite; unauthenticated pages often show login walls, so
    most results will still land as `not_observed` with reason recorded.
    """
    from leadbeast.research.autorun import run_batch_browser
    try:
        async with session_scope() as s:
            counts = await run_batch_browser(s, limit=max(1, min(100, int(limit))))
    except Exception as e:
        logger.warning("research.autorun_browser_error", error=str(e))
        return JSONResponse({"error": str(e)}, status_code=500)
    return JSONResponse({"ok": True, "counts": counts})


@app.get("/opportunities.csv")
async def opportunities_csv(campaign: str | None = None) -> HTMLResponse:
    """Export the current opportunities table as CSV."""
    import csv
    import io
    from fastapi.responses import StreamingResponse
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "business_name", "trade", "size_band", "class", "total",
        "gap_summary", "status", "phone",
    ])
    try:
        async with session_scope() as s:
            rows = await opportunity_rows(
                s, limit=1000,
                campaign_id=UUID(campaign) if campaign else None,
            )
            for r in rows:
                w.writerow([
                    r.name, r.trade or "", r.size_band, r.cls,
                    f"{r.total:.1f}", r.gap_summary, r.status, r.phone or "",
                ])
    except Exception as e:
        logger.warning("opportunities.csv_error", error=str(e))
    buf.seek(0)
    return StreamingResponse(
        iter([buf.read()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=opportunities.csv"},
    )  # type: ignore[return-value]


@app.get("/business/{business_id}/report")
async def business_visibility_report(business_id: str, format: str = "html") -> HTMLResponse:
    """Render the Visibility Audit for a business — HTML by default, ?format=pdf for PDF."""
    from fastapi.responses import Response
    from leadbeast.audit.assembler import build_audit
    from leadbeast.audit.report import render_audit_html, render_audit_pdf
    from leadbeast.scoring.builder import build_facts
    from sqlalchemy import select as _select
    from leadbeast.core.models import Business as _Business
    try:
        biz_uuid = UUID(business_id)
        async with session_scope() as s:
            biz = await s.get(_Business, biz_uuid)
            if biz is None:
                return HTMLResponse("Business not found", status_code=404)
            facts = await build_facts(s, business_id=biz_uuid)
        audit = build_audit(
            business_id=biz_uuid, business_name=biz.canonical_name, facts=facts,
        )
        if format == "pdf":
            pdf = render_audit_pdf(audit)
            return Response(
                content=pdf, media_type="application/pdf",
                headers={"Content-Disposition": f'attachment; filename="visibility-audit-{biz.canonical_name}.pdf"'},
            )  # type: ignore[return-value]
        return HTMLResponse(render_audit_html(audit))
    except Exception as e:
        logger.warning("audit_report.error", error=str(e))
        return HTMLResponse(f"Error rendering audit: {e}", status_code=500)


# In-memory cache for Groq-generated insights. Key: (business_id,
# snapshot_id); value: (html, ts_epoch). Evicts entries older than 1 hour
# and caps at ~512 entries. Stops the "every Business 360 page load
# triggers a Groq call" pattern that was burning tokens for no benefit —
# the underlying evidence only changes when a new score_snapshot lands.
_AI_INSIGHTS_CACHE: dict[tuple[str, str], tuple[str, float]] = {}
_AI_INSIGHTS_TTL = 3600.0
_AI_INSIGHTS_MAX = 512


def _ai_cache_get(key: tuple[str, str]) -> str | None:
    import time
    entry = _AI_INSIGHTS_CACHE.get(key)
    if entry is None:
        return None
    html, ts = entry
    if time.time() - ts > _AI_INSIGHTS_TTL:
        _AI_INSIGHTS_CACHE.pop(key, None)
        return None
    return html


def _ai_cache_put(key: tuple[str, str], html: str) -> None:
    import time
    if len(_AI_INSIGHTS_CACHE) >= _AI_INSIGHTS_MAX:
        # Evict the oldest 20% to keep cache from growing unbounded.
        old = sorted(_AI_INSIGHTS_CACHE.items(), key=lambda kv: kv[1][1])[: _AI_INSIGHTS_MAX // 5]
        for k, _ in old:
            _AI_INSIGHTS_CACHE.pop(k, None)
    _AI_INSIGHTS_CACHE[key] = (html, time.time())


@app.get("/business/{business_id}/ai-insights")
async def ai_insights_fragment(
    request: Request, business_id: str, refresh: int = 0,
) -> HTMLResponse:
    """Groq-generated insights fragment for Business 360 — called via HTMX.

    Cached per (business_id, snapshot_id) for 1 hour so repeated Business
    360 page loads don't re-hit Groq every time (old behaviour burned
    tokens for no new info — insights only change when a new
    score_snapshot lands). Pass ?refresh=1 to force a regenerate.
    """
    from leadbeast.ai.client import get_model_client
    from leadbeast.api.business_360_query import rich_business_360
    try:
        biz_uuid = UUID(business_id)
        async with session_scope() as s:
            data = await rich_business_360(s, business_id=biz_uuid)
        biz = data.get("business")
        snap = data.get("snapshot")
        if biz is None or snap is None:
            return HTMLResponse("<p class='muted'>Score this business first.</p>")

        cache_key = (business_id, str(snap.id))
        if not refresh:
            cached = _ai_cache_get(cache_key)
            if cached is not None:
                return HTMLResponse(cached + '<div style="margin-top:6px;font-size:11px;color:var(--text-muted);">cached · <a href="/business/' + business_id + '/ai-insights?refresh=1" hx-get="/business/' + business_id + '/ai-insights?refresh=1" hx-target="#ai-insights-' + business_id + '" hx-swap="innerHTML">refresh</a></div>')

        problems = data.get("problems") or []
        evidence = data.get("evidence") or []
        top_signals = ", ".join(e["signal"] for e in evidence[:6])
        problem_list = "\n".join(f"- {p.name} (Area: {p.area}, strength {p.strength})" for p in problems)
        prompt = f"""You are a sales intelligence analyst. The business is:

Name: {biz.canonical_name}
Trade: {biz.trade or "(unknown)"}
Size: {biz.size_band or "unknown"}
Score: {snap.total:.1f}/100 (Class {snap.cls}, confidence {snap.confidence})
Need/Ability/Timing/Reach: {snap.need:.0f}/{snap.ability:.0f}/{snap.timing:.0f}/{snap.reach:.0f}

Top signals observed: {top_signals}

Problems found:
{problem_list or "(none yet)"}

Give three VERY short, concrete bullets, no fluff:
1. WHY THIS RANKS HERE — one sentence citing the top 2 signals.
2. WHAT TO SAY FIRST — a 1-2 sentence opener referencing one specific finding.
3. OBJECTIONS TO EXPECT — one short sentence naming the likely pushback.

Keep each bullet under 25 words. Plain English only.
"""
        client = get_model_client()
        try:
            text = await client.text(prompt, max_tokens=256)
        except Exception as e:
            return HTMLResponse(f"<p class='muted'>AI unavailable: {e}</p>")
        safe_text = text.replace("\n", "<br>")
        html_block = f"<div style='font-size:0.9rem; line-height:1.5;'>{safe_text}</div>"
        _ai_cache_put(cache_key, html_block)
        return HTMLResponse(html_block + '<div style="margin-top:6px;font-size:11px;color:var(--text-muted);">fresh · <a href="/business/' + business_id + '/ai-insights?refresh=1" hx-get="/business/' + business_id + '/ai-insights?refresh=1" hx-target="#ai-insights-' + business_id + '" hx-swap="innerHTML">refresh</a></div>')
    except Exception as e:
        logger.warning("ai_insights.error", error=str(e))
        return HTMLResponse(f"<p class='muted'>Error: {e}</p>")
