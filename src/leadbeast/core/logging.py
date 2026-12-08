"""structlog JSON configuration — one run_id per pipeline run (Dev Spec §4)."""

from __future__ import annotations

import logging
import sys
from contextvars import ContextVar
from typing import Any

import structlog

from leadbeast.core.config import get_settings

_run_id_var: ContextVar[str | None] = ContextVar("run_id", default=None)


def _add_run_id(_: Any, __: Any, event_dict: dict[str, Any]) -> dict[str, Any]:
    rid = _run_id_var.get()
    if rid is not None:
        event_dict["run_id"] = rid
    return event_dict


def set_run_id(run_id: str) -> None:
    """Set the run_id for all subsequent log lines in this context."""
    _run_id_var.set(run_id)


def clear_run_id() -> None:
    _run_id_var.set(None)


def configure_logging() -> None:
    """Call once at process start. Idempotent."""
    settings = get_settings()
    level = getattr(logging, settings.log_level.upper(), logging.INFO)

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=level,
    )

    processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        _add_run_id,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    if settings.environment == "dev":
        processors.append(structlog.dev.ConsoleRenderer())
    else:
        processors.append(structlog.processors.JSONRenderer())

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)
