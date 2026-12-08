"""Shared exception types.

Workers catch these and translate to evidence state `unknown` (never silently drop).
"""

from __future__ import annotations


class LeadBeastError(Exception):
    """Root exception."""


class ConfigError(LeadBeastError):
    """Missing or invalid configuration."""


class SourceError(LeadBeastError):
    """Base for all source-adapter failures."""


class SourceBlocked(SourceError):
    """Source returned 403/429/CAPTCHA — do not retry aggressively; mark degraded."""


class SourceTimeout(SourceError):
    pass


class SourceParseError(SourceError):
    pass


class PolicyDenied(LeadBeastError):
    """policy.check returned deny. Reasons attached."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = reasons


class BudgetExceeded(LeadBeastError):
    """Cost guard refused a reserve."""

    def __init__(self, connector: str, cap_cents: int) -> None:
        super().__init__(f"{connector} would exceed cap ({cap_cents}¢)")
        self.connector = connector
        self.cap_cents = cap_cents


class CircuitOpen(LeadBeastError):
    """Connector health probe is open — jobs should pause."""


class ValidationFailed(LeadBeastError):
    """Pydantic or cited-extraction span check failed."""
