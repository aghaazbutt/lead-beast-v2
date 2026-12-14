"""LeadBeast CLI — thin wrappers over service functions (Dev Spec §14 + §15.4).

Every command is a Typer subcommand that enqueues jobs or runs pure service calls;
long work never blocks the CLI.
"""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from leadbeast.core.config import get_settings
from leadbeast.core.logging import configure_logging, get_logger
from leadbeast.core.seed_source_registry import seed_source_registry

configure_logging()
logger = get_logger(__name__)
console = Console()

app = typer.Typer(no_args_is_help=True, help="LeadBeast — lead discovery engine")
db_app = typer.Typer(no_args_is_help=True)
campaign_app = typer.Typer(no_args_is_help=True)
run_app = typer.Typer(no_args_is_help=True)
golden_app = typer.Typer(no_args_is_help=True)
health_app = typer.Typer(no_args_is_help=True)
pack_app = typer.Typer(no_args_is_help=True)

pipeline_app = typer.Typer(no_args_is_help=True)

app.add_typer(db_app, name="db")
app.add_typer(campaign_app, name="campaign")
app.add_typer(run_app, name="run")
app.add_typer(golden_app, name="golden")
app.add_typer(health_app, name="health")
app.add_typer(pack_app, name="pack")
app.add_typer(pipeline_app, name="pipeline")


@app.command()
def version() -> None:
    """Print version and effective settings summary."""
    settings = get_settings()
    console.print("[bold]leadbeast[/bold] 0.1.0")
    console.print(f"environment: {settings.environment}")
    console.print(f"model_client: {settings.model_client}")


# ---- db --------------------------------------------------------------------
@db_app.command("migrate")
def db_migrate(revision: str = "head") -> None:
    """Run Alembic migrations (default: upgrade to head)."""
    from alembic import command
    from alembic.config import Config

    cfg = Config("alembic.ini")
    command.upgrade(cfg, revision)
    console.print(f"[green]migrated to {revision}[/green]")


@db_app.command("downgrade")
def db_downgrade(revision: str = "-1") -> None:
    """Roll back one migration (danger)."""
    from alembic import command
    from alembic.config import Config

    cfg = Config("alembic.ini")
    command.downgrade(cfg, revision)
    console.print(f"[yellow]downgraded to {revision}[/yellow]")


# ---- seed ------------------------------------------------------------------
@app.command("seed")
def seed(packs_dir: Path = Path("packs")) -> None:
    """Seed the source_registry (S01–S47) + default packs."""
    import asyncio

    from sqlalchemy import select

    from leadbeast.core.db import session_scope
    from leadbeast.core.models import Pack, SourceRegistry
    from leadbeast.packs.loader import load_pack

    async def _seed() -> None:
        rows = seed_source_registry()
        async with session_scope() as s:
            # Upsert source_registry
            for r in rows:
                existing = await s.get(SourceRegistry, r["source_id"])
                if existing:
                    for k, v in r.items():
                        setattr(existing, k, v)
                else:
                    s.add(SourceRegistry(**r))
            console.print(f"[green]seeded {len(rows)} source_registry rows[/green]")

            # Load every pack YAML in packs_dir
            loaded = 0
            for d in sorted(packs_dir.iterdir()):
                if not d.is_dir():
                    continue
                if not (d / "pack.yaml").exists():
                    console.print(f"[yellow]skip {d.name}: no pack.yaml[/yellow]")
                    continue
                spec = load_pack(d)
                existing_pack = (
                    await s.execute(
                        select(Pack).where(Pack.name == spec.id, Pack.version == spec.version)
                    )
                ).scalar_one_or_none()
                if existing_pack:
                    continue
                s.add(
                    Pack(
                        name=spec.id,
                        version=spec.version,
                        spec=spec.model_dump(mode="json"),
                        active=True,
                    )
                )
                loaded += 1
            console.print(f"[green]loaded {loaded} packs[/green]")

    asyncio.run(_seed())


# ---- pack ------------------------------------------------------------------
@pack_app.command("validate")
def pack_validate(pack_dir: Path) -> None:
    """Validate a pack YAML without touching the database."""
    from leadbeast.packs.loader import load_pack

    spec = load_pack(pack_dir)
    console.print(f"[green]{spec.id} v{spec.version} — {len(spec.all_signals())} signals, "
                  f"{len(spec.problems)} problems[/green]")


@pack_app.command("show")
def pack_show(pack_dir: Path) -> None:
    """Pretty-print a loaded pack."""
    import json

    from leadbeast.packs.loader import load_pack

    spec = load_pack(pack_dir)
    console.print_json(json.dumps(spec.model_dump(mode="json"), indent=2))


# ---- campaign --------------------------------------------------------------
@campaign_app.command("create")
def campaign_create(
    offer_id: str = typer.Option(..., "--offer"),
    pack: str = typer.Option("visibility_gap", "--pack"),
    area: str = typer.Option(..., "--area", help='e.g. "Albany, NY"'),
) -> None:
    """Create a campaign (Dev Spec §14 CLI table)."""
    console.print(f"[blue]TODO: create campaign for offer={offer_id} pack={pack} area={area}[/blue]")


@campaign_app.command("dry-run")
def campaign_dry_run(campaign_id: str, sample: int = 50) -> None:
    """Dry-run — run stages 1–6 on a small sample, report cost + class mix."""
    console.print(f"[blue]TODO: dry-run campaign {campaign_id} sample={sample}[/blue]")


# ---- run -------------------------------------------------------------------
@run_app.command("collect")
def run_collect(campaign_id: str, source: str = "overpass") -> None:
    """Enqueue collect stage for a campaign."""
    console.print(f"[blue]TODO: enqueue collect_source for {campaign_id} source={source}[/blue]")


@run_app.command("detect")
def run_detect(campaign_id: str, only: str = "") -> None:
    """Enqueue detector stage; --only limits to a comma-separated list."""
    console.print(f"[blue]TODO: enqueue run_detectors for {campaign_id} only={only or '*'}[/blue]")


@app.command("score")
def score_campaign(campaign: str, rescore_all: bool = False) -> None:
    """Re-score every business in a campaign."""
    console.print(
        f"[blue]TODO: score_business tasks for {campaign} rescore_all={rescore_all}[/blue]"
    )


# ---- golden ----------------------------------------------------------------
@golden_app.command("import")
def golden_import(labels_csv: Path) -> None:
    """Import golden-set labels from CSV with columns: business_id,signal,truth."""
    import asyncio
    import csv
    from leadbeast.core.db import session_scope
    from leadbeast.core.models import GoldenLabel

    async def _run() -> None:
        added = 0
        async with session_scope() as s:
            with open(labels_csv, newline="", encoding="utf-8") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    bid = row.get("business_id") or row.get("id")
                    signal = row.get("signal")
                    truth = row.get("truth") or row.get("label")
                    if not (bid and signal and truth):
                        continue
                    from uuid import UUID
                    s.add(GoldenLabel(
                        business_id=UUID(bid),
                        signal=signal,
                        truth=truth,
                        labelled_by="cli",
                    ))
                    added += 1
        console.print(f"[green]imported {added} golden labels[/green]")

    asyncio.run(_run())


@golden_app.command("report")
def golden_report() -> None:
    """Print precision per signal — ≥90% is Live, else Held back."""
    import asyncio
    from leadbeast.core.db import session_scope
    from leadbeast.market.views import signal_precision

    async def _run() -> None:
        async with session_scope() as s:
            rows = await signal_precision(s)
        if not rows:
            console.print("[yellow]no golden labels yet. Run `leadbeast golden import labels.csv`.[/yellow]")
            return
        t = Table(title="Signal precision (golden set)")
        t.add_column("Signal"); t.add_column("Precision", justify="right")
        t.add_column("N", justify="right"); t.add_column("Status")
        for r in rows:
            colour = "green" if r.status == "Live" else "yellow"
            t.add_row(r.signal, f"{r.precision:.2f}", str(r.n), f"[{colour}]{r.status}[/{colour}]")
        console.print(t)

    asyncio.run(_run())


# ---- health ----------------------------------------------------------------
@health_app.command("probe")
def health_probe(target: str = "all") -> None:
    """Probe connectors + model clients. `--all` runs every one."""
    import asyncio

    from leadbeast.sources.overpass import OverpassSource

    async def _probe() -> list[tuple[str, str]]:
        results: list[tuple[str, str]] = []
        if target in ("all", "overpass", "sources"):
            results.append(("S10 Overpass", await OverpassSource().probe()))
        return results

    rows = asyncio.run(_probe())
    t = Table(title="Connector health")
    t.add_column("Target")
    t.add_column("Status")
    for name, status in rows:
        colour = "green" if status == "healthy" else "yellow"
        t.add_row(name, f"[{colour}]{status}[/{colour}]")
    console.print(t)


# ---- pipeline --------------------------------------------------------------
@pipeline_app.command("seed-synthetic")
def pipeline_seed_synthetic(count: int = 5) -> None:
    """Seed N realistic SourceRecord rows so the pipeline + UI work offline.

    Useful when Overpass is unreachable (IP ban). Mimics what Overpass would
    return for a small HVAC/plumbing/cafe sample around Albany, NY.
    """
    import asyncio
    import random

    from leadbeast.core.db import session_scope
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import SourceRecord

    sample = [
        {"name": "Hartwell Heating and Air", "website": "roto-rooter.com", "phone": "+15185550142", "trade": "hvac"},
        {"name": "Lakeview Family Dental", "website": "bankrate.com", "phone": "+15185550199", "trade": "dentist"},
        {"name": "Norris Roofing Crew", "website": "example.com", "phone": "+13155550100", "trade": "roofer"},
        {"name": "Bishop and Sons Electric", "website": "google.com", "phone": "+15855550101", "trade": "electrician"},
        {"name": "Maple Street Bakery", "website": "wikipedia.org", "phone": "+17165550102", "trade": "bakery"},
        {"name": "Corbin Auto Repair", "website": "iana.org", "phone": "+15185550199", "trade": "auto_repair"},
        {"name": "ABC HVAC Services", "website": "python.org", "phone": "+15185552020", "trade": "hvac"},
        {"name": "Downtown Cafe", "website": "fastapi.tiangolo.com", "phone": "+15185552121", "trade": "cafe"},
    ]

    async def _run() -> None:
        async with session_scope() as s:
            for i, b in enumerate(sample[:count]):
                rec = SourceRecord(
                    id=new_id(),
                    source="S10",
                    external_id=f"synthetic:{i}",
                    payload={
                        "name": b["name"],
                        "phone": b["phone"],
                        "website": f"https://{b['website']}",
                        "addr_street": "100 Main St",
                        "addr_city": "Albany",
                        "addr_state": "NY",
                        "addr_postcode": "12207",
                        "trade_tags": {"craft": b["trade"]},
                        "lat": 42.65 + random.uniform(-0.05, 0.05),
                        "lng": -73.75 + random.uniform(-0.05, 0.05),
                        "osm_tags": {"craft": b["trade"]},
                    },
                )
                s.add(rec)
        console.print(f"[green]seeded {count} synthetic source_record rows[/green]")

    asyncio.run(_run())


@pipeline_app.command("run")
def pipeline_run(
    lat: float | None = typer.Option(None, help="Center latitude (ignored if --area is used)"),
    lng: float | None = typer.Option(None, help="Center longitude (ignored if --area is used)"),
    area: str | None = typer.Option(
        None, "--area",
        help='Human area string, e.g. "Albany, NY" — auto-geocoded via Nominatim',
    ),
    trade: str = typer.Option(
        "local_services",
        "--trade",
        help="Trade category: hvac, dentist, restaurant, cafe, plumbing, roofing, auto_repair, …",
    ),
    radius_km: float = typer.Option(5.0),
    pack: str = typer.Option("visibility_gap"),
    limit: int = typer.Option(30),
    category: list[str] = typer.Option(None, "--category", help="Override: raw Overpass filter, e.g. amenity=restaurant"),
) -> None:
    """Run the full collect → resolve → detect → score pipeline against the DB.

    Two input shapes:
      - `--area "Albany, NY" --trade hvac`      (human-friendly, geocoded automatically)
      - `--lat 42.65 --lng -73.75 --radius-km 5`  (explicit coordinates)

    Writes source_record, business, identity_link, evidence_event, score_snapshot,
    gate_result, audit rows. Idempotent — reruns skip already-seen SourceRecords.
    """
    import asyncio
    from pathlib import Path
    from sqlalchemy import select

    from leadbeast.core.db import session_scope
    from leadbeast.core.ids import new_id
    from leadbeast.core.models import Campaign, Offer, Pack as PackRow
    from leadbeast.geo.geocoder import geocode
    from leadbeast.jobs.pipeline import full_pipeline
    from leadbeast.packs.loader import load_pack
    from leadbeast.sources.trades import filters_for_trade, known_trades

    async def _run() -> None:
        nonlocal lat, lng
        # Resolve --area → lat/lng
        if area:
            console.print(f"[blue]geocoding {area!r}…[/blue]")
            g = await geocode(area)
            if g is None:
                console.print(f"[red]could not geocode {area!r}[/red]")
                raise typer.Exit(1)
            lat, lng = g.lat, g.lng
            console.print(f"[green]{area} → ({lat:.4f}, {lng:.4f}) · {g.label}[/green]")
        if lat is None or lng is None:
            lat, lng = 42.6526, -73.7562  # default: Albany, NY
            console.print(f"[yellow]no --area or --lat/--lng; defaulting to Albany, NY[/yellow]")

        # Resolve --trade → Overpass filters (unless --category overrides)
        if category:
            filters = list(category)
            console.print(f"[blue]using raw Overpass filters: {filters}[/blue]")
        else:
            if trade.lower() in ("", "all", "any"):
                filters = filters_for_trade("local_services")
            else:
                filters = filters_for_trade(trade)
                if trade.lower() not in known_trades() and trade.lower() != "local_services":
                    console.print(
                        f"[yellow]unknown trade {trade!r}; falling back to guess filters: {filters}. "
                        f"Known: {', '.join(known_trades()[:12])}…[/yellow]"
                    )
                else:
                    console.print(f"[blue]trade {trade!r} → {len(filters)} Overpass filter(s)[/blue]")

        pack_spec = load_pack(Path(f"packs/{pack}"))
        async with session_scope() as s:
            # Ensure an offer + campaign exist
            offer = (await s.execute(select(Offer))).scalars().first()
            if offer is None:
                offer = Offer(
                    name="Visibility audit and fix",
                    monthly_fee=149.0,
                    customer_value_low=357.0,
                    customer_value_high=745.0,
                )
                s.add(offer)
                await s.flush()
            pack_row = (await s.execute(
                select(PackRow).where(PackRow.name == pack_spec.id, PackRow.version == pack_spec.version)
            )).scalar_one_or_none()
            if pack_row is None:
                console.print("[red]pack not seeded. Run `leadbeast seed`.[/red]")
                raise typer.Exit(1)
            campaign = Campaign(
                id=new_id(),
                offer_id=offer.id,
                pack_id=pack_row.id,
                name=f"{trade} @ {area or f'({lat:.3f},{lng:.3f})'} r={radius_km}km",
                area=area or f"{lat},{lng}",
                size_min=pack_spec.size_min,
                size_max=pack_spec.size_max,
                score_threshold=70,
                status="running",
            )
            s.add(campaign)
            await s.flush()

            stats = await full_pipeline(
                s,
                campaign_id=campaign.id,
                lat=lat, lng=lng, radius_km=radius_km,
                pack=pack_spec,
                limit=limit,
                categories=filters,
            )
            campaign.status = "completed"

        t = Table(title="Pipeline run complete")
        t.add_column("Stage"); t.add_column("Count", justify="right")
        t.add_row("Source records fetched", str(stats.source_records))
        t.add_row("Businesses created", str(stats.businesses_created))
        t.add_row("Businesses merged", str(stats.businesses_merged))
        t.add_row("Detectors run", str(stats.detectors_run))
        t.add_row("Evidence events", str(stats.evidence_events))
        t.add_row("Businesses scored", str(stats.scored))
        for cls in ("A", "B", "C", "D", "review"):
            t.add_row(f"  class {cls}", str(stats.class_mix.get(cls, 0)))
        console.print(t)
        console.print(f"\n[green]Open http://localhost:8000/opportunities to browse the results.[/green]")

    asyncio.run(_run())


# ---- workers ---------------------------------------------------------------
@app.command("worker")
def worker(
    queues: str = "pipeline,alerts,default",
    concurrency: int = 8,
) -> None:
    """Run the Procrastinate worker loop on the given queues.

    Default concurrency is 8 — process_business is I/O-bound (HTTP calls to
    Google, websites, Overture), so 8 parallel tasks drain a 79-business
    backlog in ~5 min instead of ~3 hours at concurrency=1.
    """
    import asyncio

    from leadbeast.jobs.app import procrastinate_app

    async def _run() -> None:
        async with procrastinate_app.open_async():
            console.print(
                f"[green]worker started on queues: {queues} "
                f"(concurrency={concurrency})[/green]"
            )
            await procrastinate_app.run_worker_async(
                queues=[q.strip() for q in queues.split(",") if q.strip()],
                wait=True,
                concurrency=concurrency,
            )

    asyncio.run(_run())


@app.command("scheduler")
def scheduler(interval_min: int = 15) -> None:
    """Enqueue periodic jobs (alerts evaluator etc.) every `interval_min` minutes."""
    import asyncio
    import time

    from leadbeast.jobs.app import (
        evaluate_watches_task,
        procrastinate_app,
        sweep_unprocessed_task,
    )

    async def _run() -> None:
        async with procrastinate_app.open_async():
            console.print(f"[green]scheduler started, interval {interval_min} min[/green]")
            while True:
                try:
                    await evaluate_watches_task.defer_async()
                    await sweep_unprocessed_task.defer_async()
                    console.print("[dim]enqueued evaluate_watches + sweep_unprocessed[/dim]")
                except Exception as e:
                    console.print(f"[red]scheduler error: {e}[/red]")
                await asyncio.sleep(interval_min * 60)
                _ = time.time()

    asyncio.run(_run())


@app.command("procrastinate-schema")
def procrastinate_schema() -> None:
    """Install Procrastinate's own schema (one-time setup)."""
    import asyncio

    from leadbeast.jobs.app import procrastinate_app

    async def _run() -> None:
        async with procrastinate_app.open_async():
            await procrastinate_app.schema_manager.apply_schema_async()
            console.print("[green]procrastinate schema applied[/green]")

    asyncio.run(_run())


if __name__ == "__main__":
    app()
