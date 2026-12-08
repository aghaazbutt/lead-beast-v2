"""Live end-to-end demo — Overpass → identity → detectors → score → audit PDF.

Run with: `uv run leadbeast demo live --lat 42.6526 --lng -73.7562 --radius 5`
(default coords are Albany, NY).

Hits REAL public endpoints. Respects polite rate limits. No database required.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx

from leadbeast.audit.assembler import build_audit
from leadbeast.audit.report import render_audit_html, render_audit_pdf
from leadbeast.core.clock import now
from leadbeast.core.config import get_settings
from leadbeast.core.ids import new_id
from leadbeast.core.logging import configure_logging, get_logger
import leadbeast.detectors  # noqa: F401 — register all detectors
from leadbeast.detectors.base import DetectorContext
from leadbeast.detectors.listing_claimed import ListingClaimed
from leadbeast.detectors.marketing_stack import MarketingStack
from leadbeast.detectors.operating_style import OperatingStyleDetector
from leadbeast.detectors.schema_presence import SchemaPresence
from leadbeast.detectors.size_estimate import SizeEstimate
from leadbeast.detectors.vitality import VitalityDetector
from leadbeast.detectors.website_presence import WebsitePresence
from leadbeast.detectors.website_quality import WebsiteQuality
from leadbeast.detectors.agency.email_capture import EmailCapturePresent
from leadbeast.detectors.agency.ssl_present import SSLPresent
from leadbeast.evidence.fold import resolve
from leadbeast.evidence.freshness import freshness_for
from leadbeast.identity.compare import compare
from leadbeast.identity.decide import decide
from leadbeast.identity.normalize import normalize
from leadbeast.packs.loader import load_pack
from leadbeast.scoring.engine import score
from leadbeast.scoring.facts import Facts
from leadbeast.sources.base import SourceQuery
from leadbeast.sources.overpass import OverpassSource

configure_logging()
logger = get_logger(__name__)


async def _run_detectors(ctx: DetectorContext) -> list[Any]:
    """Run a representative subset of detectors concurrently."""
    detectors = [
        WebsitePresence(),
        WebsiteQuality(),
        SchemaPresence(),
        MarketingStack(),
        ListingClaimed(),
        VitalityDetector(),
        SizeEstimate(),
        OperatingStyleDetector(),
        EmailCapturePresent(),
        SSLPresent(),
    ]
    tasks = [d.run(ctx) for d in detectors]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    events: list[Any] = []
    for i, r in enumerate(results):
        if isinstance(r, Exception):
            logger.warning("detector_failed", detector=detectors[i].name, error=str(r))
            continue
        events.extend(r.events)
    return events


async def live_demo(
    *,
    lat: float = 42.6526,  # Albany, NY
    lng: float = -73.7562,
    radius_km: float = 5.0,
    pack_dir: str = "packs/visibility_gap",
    out_dir: str = "/tmp/leadbeast_demo",
    sample: int = 3,
) -> dict[str, Any]:
    """Execute the full pipeline on real public data."""

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    pack = load_pack(Path(pack_dir))
    print(f"[1/6] Loaded pack '{pack.id}' v{pack.version} ({len(pack.all_signals())} signals)")

    # --- Discovery (real Overpass hit) --------------------------------------
    print(f"[2/6] Querying Overpass around ({lat}, {lng}) radius {radius_km}km…")
    source = OverpassSource()
    records: list[Any] = []
    async for rec in source.fetch(
        SourceQuery(lat=lat, lng=lng, radius_km=radius_km, limit=20)
    ):
        records.append(rec)
    if not records:
        return {"error": "no records returned from Overpass"}
    print(f"       Found {len(records)} businesses.")

    # --- Identity (dedupe by phone/domain/name) -----------------------------
    print("[3/6] Running identity resolution on all records…")
    normalized = []
    for r in records:
        p = r.payload
        normalized.append(
            (
                r,
                normalize(
                    name=p.get("name", "unknown"),
                    phone=p.get("phone"),
                    website=p.get("website"),
                    postcode=p.get("addr_postcode"),
                ),
            )
        )
    duplicates = 0
    for i in range(len(normalized)):
        for j in range(i + 1, len(normalized)):
            d = decide(compare(normalized[i][1], normalized[j][1]))
            if d.kind == "merge":
                duplicates += 1
    print(f"       Candidate merges (>=0.85): {duplicates}")

    # --- Pick first N with a website for the full detector pass -------------
    with_site = [(r, n) for r, n in normalized if n.domain][:sample]
    if not with_site:
        print("       (No businesses in this area have a website tag in OSM — using first few anyway)")
        with_site = normalized[:sample]

    print(f"[4/6] Running detectors on {len(with_site)} business(es)…")
    summaries: list[dict[str, Any]] = []
    for rec, nrm in with_site:
        biz_id = new_id()
        name = rec.payload.get("name", "unknown")
        ctx = DetectorContext(
            business_id=biz_id,
            name=name,
            domain=nrm.domain,
            website=rec.payload.get("website"),
            phone_e164=nrm.phone_e164,
            address={
                "street": rec.payload.get("addr_street"),
                "city": rec.payload.get("addr_city"),
                "state": rec.payload.get("addr_state"),
                "postcode": rec.payload.get("addr_postcode"),
            },
            trade=next(iter(rec.payload.get("trade_tags", {}).values()), None),
            raw={"osm_tags": rec.payload.get("osm_tags", {})},
        )
        events = await _run_detectors(ctx)
        print(f"       {name!r:>40}: {len(events)} evidence events")

        # Fold per signal
        now_ts = now()
        from collections import defaultdict
        events_by_signal: dict[str, list[Any]] = defaultdict(list)
        for ev in events:
            events_by_signal[ev.signal].append(ev)
        resolved = {
            sig: resolve(evs, window=freshness_for(sig), now=now_ts)
            for sig, evs in events_by_signal.items()
        }
        vitality_count = sum(
            1 for r in resolved.values()
            if r.signal in ("open_status", "has_website", "recent_activity", "licence_active")
            and r.state in ("observed_yes", "manually_verified")
        )

        # Score
        facts = Facts(
            business_id=biz_id,
            resolved=resolved,
            vitality_signals_present=vitality_count,
            service_fit=100.0,
            winnability=70.0,
            has_usable_contact=bool(nrm.phone_e164 or nrm.domain),
        )
        result = score(facts, pack)
        print(
            f"           → class={result.cls} total={result.total} "
            f"need={result.need} ability={result.ability} "
            f"timing={result.timing} reach={result.reach} coverage={result.coverage}"
        )

        # Audit
        audit = build_audit(
            business_id=biz_id,
            business_name=name,
            facts=facts,
            monthly_fee=149.0,
            customer_value_low=357.0,
            customer_value_high=745.0,
        )
        html_path = out / f"{str(biz_id)[:8]}_{name.replace(' ', '_')[:40]}.html"
        html_path.write_text(render_audit_html(audit), encoding="utf-8")

        summaries.append({
            "business_id": str(biz_id),
            "name": name,
            "domain": nrm.domain,
            "class": result.cls,
            "total": result.total,
            "evidence_events": len(events),
            "html_report": str(html_path),
        })

    # --- Try to render one PDF ---------------------------------------------
    print("[5/6] Rendering one PDF via WeasyPrint…")
    if summaries:
        first = with_site[0][0]
        biz_id = new_id()
        audit_facts = Facts(business_id=biz_id, resolved={})
        audit = build_audit(business_id=biz_id, business_name=first.payload.get("name", "demo"), facts=audit_facts)
        try:
            pdf_bytes = render_audit_pdf(audit)
            pdf_path = out / "sample_audit.pdf"
            pdf_path.write_bytes(pdf_bytes)
            print(f"       PDF written: {pdf_path} ({len(pdf_bytes)} bytes)")
            summaries.append({"pdf_sample": str(pdf_path), "bytes": len(pdf_bytes)})
        except Exception as e:
            print(f"       PDF skipped ({e})")

    print("[6/6] Done.")
    return {
        "operator": get_settings().operator_name or "unset",
        "records_from_overpass": len(records),
        "summaries": summaries,
        "out_dir": str(out),
    }


async def single_demo(
    *,
    domain: str,
    business_name: str | None = None,
    pack_dir: str = "packs/visibility_gap",
    out_dir: str = "/tmp/leadbeast_demo",
) -> dict[str, Any]:
    """Run the full detector→fold→score→audit pipeline on ONE real website.

    No Overpass. No database. Pure demonstration of Phase 2 against a live URL.
    """
    from collections import defaultdict

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    pack = load_pack(Path(pack_dir))
    biz_id = new_id()
    name = business_name or domain

    # Resolve HTTP first to grab real HTML + title for display.
    url = domain if domain.startswith("http") else f"https://{domain}"
    page_title = None
    phone_from_page = None
    try:
        async with httpx.AsyncClient(
            timeout=15.0,
            headers={"User-Agent": get_settings().user_agent},
            follow_redirects=True,
        ) as client:
            r = await client.get(url)
        html = r.text
        import re
        m = re.search(r"<title>(.+?)</title>", html, re.IGNORECASE | re.DOTALL)
        if m:
            page_title = m.group(1).strip()[:120]
        p = re.search(r"tel:\+?[\d\-\(\)\s]{10,}", html)
        if p:
            phone_from_page = re.sub(r"[^\d+]", "", p.group(0).replace("tel:", ""))
    except Exception as e:
        return {"error": f"could not fetch {url}: {e}"}

    nrm = normalize(name=business_name or page_title or domain, phone=phone_from_page, website=url)

    print(f"Business: {name!r}")
    print(f"  URL: {r.request.url} → {r.url} ({r.status_code})")
    print(f"  Page <title>: {page_title!r}")
    print(f"  Normalized name: {nrm.name!r}")
    print(f"  Normalized domain: {nrm.domain!r}")
    print(f"  Normalized phone: {nrm.phone_e164!r}")

    ctx = DetectorContext(
        business_id=biz_id,
        name=nrm.name or domain,
        domain=nrm.domain,
        website=url,
        phone_e164=nrm.phone_e164,
        raw={"osm_tags": {}, "html": html},
    )

    print("\n[detectors] Running…")
    events = await _run_detectors(ctx)
    print(f"  {len(events)} evidence events emitted")

    events_by_signal: dict[str, list[Any]] = defaultdict(list)
    for ev in events:
        events_by_signal[ev.signal].append(ev)

    now_ts = now()
    resolved = {
        sig: resolve(evs, window=freshness_for(sig), now=now_ts)
        for sig, evs in events_by_signal.items()
    }

    print("\n[fold] Resolved signals:")
    for sig, r in sorted(resolved.items()):
        print(f"  {sig:<30}  {r.state:<16}  {r.source}")

    vitality_count = sum(
        1 for r in resolved.values()
        if r.signal in ("open_status", "has_website", "recent_activity", "licence_active")
        and r.state in ("observed_yes", "manually_verified")
    )

    facts = Facts(
        business_id=biz_id,
        resolved=resolved,
        vitality_signals_present=vitality_count,
        service_fit=80.0,
        winnability=70.0,
        has_usable_contact=bool(nrm.phone_e164 or nrm.domain),
    )

    result = score(facts, pack)
    print("\n[score]")
    print(f"  class:      {result.cls}")
    print(f"  total:      {result.total}")
    print(f"  need:       {result.need}")
    print(f"  ability:    {result.ability}")
    print(f"  timing:     {result.timing}")
    print(f"  reach:      {result.reach}")
    print(f"  confidence: {result.confidence}")
    print(f"  coverage:   {result.coverage}")

    audit = build_audit(
        business_id=biz_id,
        business_name=business_name or page_title or domain,
        facts=facts,
        monthly_fee=149.0,
        customer_value_low=357.0,
        customer_value_high=745.0,
    )
    html_path = out / f"audit_{domain.replace('/', '_')}.html"
    html_path.write_text(render_audit_html(audit), encoding="utf-8")
    print(f"\n[audit] HTML: {html_path}")

    try:
        pdf_bytes = render_audit_pdf(audit)
        pdf_path = out / f"audit_{domain.replace('/', '_')}.pdf"
        pdf_path.write_bytes(pdf_bytes)
        print(f"[audit] PDF:  {pdf_path} ({len(pdf_bytes)} bytes)")
    except Exception as e:
        print(f"[audit] PDF skipped: {e}")

    return {
        "business_id": str(biz_id),
        "domain": domain,
        "evidence_events": len(events),
        "signals_resolved": len(resolved),
        "class": result.cls,
        "total": result.total,
        "need": result.need,
        "ability": result.ability,
        "timing": result.timing,
        "reach": result.reach,
        "html_report": str(html_path),
    }


def _entry() -> None:
    import json

    import typer

    cli = typer.Typer(no_args_is_help=True)

    @cli.command()
    def live(
        lat: float = 42.6526,
        lng: float = -73.7562,
        radius_km: float = 5.0,
        sample: int = 3,
        out_dir: str = "/tmp/leadbeast_demo",
    ) -> None:
        """End-to-end demo using Overpass + real websites."""
        result = asyncio.run(
            live_demo(lat=lat, lng=lng, radius_km=radius_km, sample=sample, out_dir=out_dir)
        )
        print()
        print(json.dumps(result, indent=2))

    @cli.command()
    def single(
        domain: str = typer.Argument(..., help="e.g. hartwellheating.com"),
        name: str | None = typer.Option(None, "--name"),
        out_dir: str = "/tmp/leadbeast_demo",
    ) -> None:
        """Run detectors → fold → score → audit on ONE real website (no Overpass)."""
        result = asyncio.run(single_demo(domain=domain, business_name=name, out_dir=out_dir))
        print()
        print(json.dumps(result, indent=2))

    cli()


if __name__ == "__main__":
    _entry()
