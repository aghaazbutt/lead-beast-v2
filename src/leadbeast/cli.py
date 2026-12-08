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

app.add_typer(db_app, name="db")
app.add_typer(campaign_app, name="campaign")
app.add_typer(run_app, name="run")
app.add_typer(golden_app, name="golden")
app.add_typer(health_app, name="health")
app.add_typer(pack_app, name="pack")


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
    """Import golden-set labels from CSV."""
    console.print(f"[blue]TODO: import golden labels from {labels_csv}[/blue]")


@golden_app.command("report")
def golden_report() -> None:
    """Print precision per signal."""
    console.print("[blue]TODO: precision per signal (Live / Held back)[/blue]")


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


# ---- workers ---------------------------------------------------------------
@app.command("worker")
def worker() -> None:
    """Run the Procrastinate worker loop (stub for Phase 1)."""
    console.print("[blue]TODO: start Procrastinate worker (Phase 2)[/blue]")


@app.command("scheduler")
def scheduler() -> None:
    """Run the periodic scheduler (nightly refresh, canary checks)."""
    console.print("[blue]TODO: start scheduler (Phase 2)[/blue]")


if __name__ == "__main__":
    app()
