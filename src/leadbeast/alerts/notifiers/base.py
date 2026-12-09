"""Notifier Protocol + delivery orchestration."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from leadbeast.alerts.card import AlertCard
from leadbeast.core.logging import get_logger

logger = get_logger(__name__)


@dataclass
class DeliveryResult:
    kind: str
    ok: bool
    detail: str


@runtime_checkable
class Notifier(Protocol):
    kind: str

    async def send(self, card: AlertCard) -> DeliveryResult: ...
    async def health(self) -> bool: ...


async def deliver(card: AlertCard, notifiers: list[Notifier]) -> list[DeliveryResult]:
    """Try each notifier in order; stop at the first confirmed success."""
    results: list[DeliveryResult] = []
    for n in notifiers:
        if not await n.health():
            results.append(DeliveryResult(kind=n.kind, ok=False, detail="unhealthy"))
            continue
        try:
            r = await asyncio.wait_for(n.send(card), timeout=120)
            results.append(r)
            if r.ok:
                return results
        except asyncio.TimeoutError:
            results.append(DeliveryResult(kind=n.kind, ok=False, detail="timeout"))
        except Exception as e:
            results.append(DeliveryResult(kind=n.kind, ok=False, detail=f"error:{e}"))
    return results
