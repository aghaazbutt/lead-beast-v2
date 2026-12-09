"""Telegram bot notifier — good for quick actions from the phone."""

from __future__ import annotations

import httpx

from leadbeast.alerts.card import AlertCard
from leadbeast.alerts.notifiers.base import DeliveryResult
from leadbeast.core.config import get_settings


class TelegramNotifier:
    kind = "telegram"

    def __init__(self, token: str | None = None, chat_id: str | None = None) -> None:
        settings = get_settings()
        self.token = token or settings.telegram_bot_token.get_secret_value()
        self.chat_id = chat_id or settings.telegram_chat_id

    async def health(self) -> bool:
        return bool(self.token and self.chat_id)

    async def send(self, card: AlertCard) -> DeliveryResult:
        if not (self.token and self.chat_id):
            return DeliveryResult(kind=self.kind, ok=False, detail="no_credentials")
        text = (
            f"*{card.title}*\n"
            f"{card.line}\n"
            f"Pressure {card.pressure} {card.direction} · {card.klass} · {card.evidence_count} evidence · {card.detected_ago}\n"
            f"[Open Business 360]({card.url})"
        )
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.post(
                    f"https://api.telegram.org/bot{self.token}/sendMessage",
                    json={
                        "chat_id": self.chat_id,
                        "text": text,
                        "parse_mode": "Markdown",
                        "disable_web_page_preview": True,
                    },
                )
            ok = r.status_code == 200 and r.json().get("ok", False)
            return DeliveryResult(kind=self.kind, ok=ok, detail="sent" if ok else f"http:{r.status_code}")
        except Exception as e:
            return DeliveryResult(kind=self.kind, ok=False, detail=f"error:{e}")
