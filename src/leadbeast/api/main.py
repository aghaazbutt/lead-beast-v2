"""FastAPI app entry — mounts routers, templates, static.

Dev Spec §14: server-rendered via Jinja + HTMX, same service functions as the
JSON API and CLI. No business logic in route handlers.
"""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from fastapi import FastAPI, Request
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

app = FastAPI(
    title="LeadBeast",
    version="0.1.0",
    description="Personal, offer-first lead discovery engine",
)

if _STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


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


@app.get("/", response_class=HTMLResponse)
async def home(request: Request) -> HTMLResponse:
    """Landing page — redirects to Opportunities once a campaign exists."""
    return templates.TemplateResponse(
        request, "home.html", {"operator": get_settings().operator_name}
    )


@app.get("/opportunities", response_class=HTMLResponse)
async def opportunities(request: Request) -> HTMLResponse:
    try:
        async with session_scope() as s:
            rows = await opportunity_rows(s, limit=100)
            stats = await opportunity_stats(s)
    except Exception as e:
        logger.warning("opportunities.db_error", error=str(e))
        rows, stats = [], {"businesses": 0, "scored": 0, "class_a_b": 0}
    return templates.TemplateResponse(
        request,
        "opportunities.html",
        {"rows": rows, "stats": stats},
    )


@app.get("/business/{business_id}", response_class=HTMLResponse)
async def business_360_page(request: Request, business_id: str) -> HTMLResponse:
    try:
        biz_uuid = UUID(business_id)
        async with session_scope() as s:
            data = await business_360(s, business_id=biz_uuid)
    except Exception as e:
        logger.warning("business360.error", error=str(e))
        data = {}
    return templates.TemplateResponse(
        request,
        "business_360.html",
        {"business_id": business_id, **data},
    )


@app.get("/campaigns/new", response_class=HTMLResponse)
async def campaign_new(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "campaign_studio.html", {})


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
    return templates.TemplateResponse(
        request, "map_targeting.html",
        {"lat": lat, "lng": lng, "radius_km": radius_km, "results": results},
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
    from leadbeast.geo.geocoder import geocode
    g = await geocode(q)
    if g is None:
        return JSONResponse({"found": False})
    return JSONResponse({
        "found": True, "lat": g.lat, "lng": g.lng,
        "label": g.label, "confidence": g.confidence,
    })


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
    return templates.TemplateResponse(request, "panic_alerts.html", {})


@app.get("/alerts/count", response_class=HTMLResponse)
async def alerts_count() -> HTMLResponse:
    """HTMX polling endpoint for the sidebar badge."""
    return HTMLResponse("0")


@app.get("/sources", response_class=HTMLResponse)
async def sources(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "sources_cost_accuracy.html", {})


@app.get("/research", response_class=HTMLResponse)
async def research(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "research_tasks.html", {})
