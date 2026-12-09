"""ntfy notifier — self-hosted phone push (recommended first channel)."""

from __future__ import annotations

import httpx

from leadbeast.alerts.card import AlertCard
from leadbeast.alerts.notifiers.base import DeliveryResult
from leadbeast.core.config import get_settings


class NtfyNotifier:
    kind = "ntfy"

    def __init__(self, url: str | None = None, topic: str | None = None) -> None:
        settings = get_settings()
        self.url = url or settings.ntfy_url
        self.topic = topic or settings.ntfy_topic

    async def health(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                r = await client.get(f"{self.url}/v1/health")
            return r.status_code in (200, 404)  # 404 OK — server up, path differs on self-host
        except Exception:
            return False

    async def send(self, card: AlertCard) -> DeliveryResult:
        payload = f"{card.line}\nPressure {card.pressure} {card.direction} · {card.klass} · {card.evidence_count} evidence"
        priority = "urgent" if card.pressure >= 85 else "default"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.post(
                    f"{self.url}/{self.topic}",
                    content=payload.encode("utf-8"),
                    headers={
                        "Title": card.title,
                        "Priority": priority,
                        "Click": card.url,
                        "Actions": "view, Open Business 360, " + card.url,
                    },
                )
            if r.status_code in (200, 201):
                return DeliveryResult(kind=self.kind, ok=True, detail="sent")
            return DeliveryResult(kind=self.kind, ok=False, detail=f"http:{r.status_code}")
        except Exception as e:
            return DeliveryResult(kind=self.kind, ok=False, detail=f"error:{e}")
