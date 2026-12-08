"""Visibility Audit HTML + PDF renderer.

Jinja → HTML → WeasyPrint PDF, matching the A4 UI Design canvas.
"""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from leadbeast.audit.assembler import AuditReport
from leadbeast.core.config import get_settings

_TEMPLATES = Path(__file__).resolve().parent.parent / "web" / "templates"

_env = Environment(
    loader=FileSystemLoader(str(_TEMPLATES)),
    autoescape=select_autoescape(["html"]),
)


def render_audit_html(audit: AuditReport) -> str:
    """Render the audit as a standalone HTML page (A4-ready)."""
    settings = get_settings()
    template = _env.get_template("visibility_report_a4.html")
    return template.render(
        audit=audit,
        operator_name=settings.operator_name or "Your Agency",
        operator_phone=settings.operator_phone or "",
        monthly_fee=f"${int(audit.payback_range[0] * 50) if audit.payback_range[0] else 'YOUR PRICE'}",
    )


def render_audit_pdf(audit: AuditReport) -> bytes:
    """Render the HTML to PDF via WeasyPrint."""
    from weasyprint import HTML  # local import — heavy dep

    html = render_audit_html(audit)
    return HTML(string=html).write_pdf() or b""
