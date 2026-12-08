"""FastAPI app entry — mounts routers, templates, static.

Dev Spec §14: server-rendered via Jinja + HTMX, same service functions as the
JSON API and CLI. No business logic in route handlers.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from leadbeast.core.clock import now
from leadbeast.core.config import get_settings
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


# Placeholder page handlers — stubbed to render their templates. Backing services
# land in Phase 2–4 per the plan.

@app.get("/opportunities", response_class=HTMLResponse)
async def opportunities(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "opportunities.html", {})


@app.get("/business/{business_id}", response_class=HTMLResponse)
async def business_360(request: Request, business_id: str) -> HTMLResponse:
    return templates.TemplateResponse(
        request, "business_360.html", {"business_id": business_id}
    )


@app.get("/campaigns/new", response_class=HTMLResponse)
async def campaign_new(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "campaign_studio.html", {})


@app.get("/map", response_class=HTMLResponse)
async def map_targeting(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "map_targeting.html", {})


@app.get("/market", response_class=HTMLResponse)
async def market(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "market_and_learning.html", {})


@app.get("/alerts", response_class=HTMLResponse)
async def alerts(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "panic_alerts.html", {})


@app.get("/sources", response_class=HTMLResponse)
async def sources(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "sources_cost_accuracy.html", {})


@app.get("/research", response_class=HTMLResponse)
async def research(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "research_tasks.html", {})
