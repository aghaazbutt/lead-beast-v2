"""Single source of time so tests can freeze it (Dev Spec §4 conventions)."""

from __future__ import annotations

from datetime import UTC, datetime


def now() -> datetime:
    """Current UTC time. Patch this in tests, never `datetime.utcnow`."""
    return datetime.now(UTC)


def utcnow_iso() -> str:
    """ISO 8601 UTC string for logging and APIs."""
    return now().isoformat()
