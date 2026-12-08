"""All adapter Protocols — the core imports only these, never vendor libraries.

Swapping a CRM, email provider, model, or data source means writing one adapter.
Dev Spec §12 lists the interfaces.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable
from uuid import UUID

if TYPE_CHECKING:
    from datetime import datetime

Status = Literal["healthy", "degraded", "down", "unknown"]


@runtime_checkable
class HealthCheck(Protocol):
    name: str

    async def probe(self) -> Status: ...


@runtime_checkable
class SourceAdapter(HealthCheck, Protocol):
    source_id: str
    cost_per_unit_cents: float

    def fetch(self, query: Any) -> AsyncIterator[Any]:  # SourceRecord — late import
        ...


@runtime_checkable
class ContactProvider(HealthCheck, Protocol):
    async def find(self, business: Any) -> list[Any]: ...
    async def verify(self, contact: Any) -> list[Any]: ...


@runtime_checkable
class CrmAdapter(HealthCheck, Protocol):
    async def upsert_business(self, biz: Any, snap: Any) -> str: ...
    async def upsert_contact(self, c: Any, crm_biz_id: str) -> str: ...
    async def log_activity(self, crm_id: str, msg: Any) -> None: ...
    async def set_stage(self, crm_id: str, stage: str) -> None: ...


@runtime_checkable
class ChannelAdapter(HealthCheck, Protocol):
    channel: str

    async def send(self, draft: Any) -> Any: ...
    def inbound(self) -> AsyncIterator[Any]: ...


@runtime_checkable
class ModelClient(HealthCheck, Protocol):
    """LLM client — Groq, Ollama, Gemini all implement this."""

    name: str

    async def json(
        self,
        prompt: str,
        schema: type[Any],
        *,
        max_tokens: int = 1024,
    ) -> Any: ...

    async def text(self, prompt: str, *, max_tokens: int = 1024) -> str: ...


@runtime_checkable
class ReportRenderer(Protocol):
    async def render(self, audit: Any, fmt: Literal["html", "pdf"]) -> bytes: ...


@runtime_checkable
class Geocoder(HealthCheck, Protocol):
    """§22 — Nominatim, Photon, paid."""

    async def forward(self, query: str) -> Any | None: ...
    async def reverse(self, lat: float, lng: float) -> str | None: ...


@runtime_checkable
class DemandSourceAdapter(HealthCheck, Protocol):
    """§23 — job_boards, gig_boards, tenders, forums, site_tech_scan."""

    name: str

    def search(self, profile: Any, area: Any | None) -> Iterable[Any]: ...


@runtime_checkable
class EmbeddingMatcher(Protocol):
    """§24.2 — local embedding model with hosted swap."""

    def embed(self, text: str) -> list[float]: ...


@runtime_checkable
class Notifier(Protocol):
    """§20.5 — ntfy, telegram, smtp, webhook, webpush, inapp."""

    kind: str

    async def send(self, card: Any) -> Any: ...
    async def health(self) -> bool: ...


@runtime_checkable
class Detector(Protocol):
    """§9 Detector SDK."""

    name: str
    version: str
    produces: tuple[str, ...]
    needs_render: bool
    cost_cents: int
    window_days: int

    async def run(self, biz: Any, fetch: Any) -> list[Any]: ...


@runtime_checkable
class SourceRecordProtocol(Protocol):
    source: str
    external_id: str
    fetched_at: datetime
    payload: dict[str, Any]
    business_id: UUID | None
