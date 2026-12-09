"""SMTP email notifier — digest + fallback."""

from __future__ import annotations

from leadbeast.alerts.card import AlertCard
from leadbeast.alerts.notifiers.base import DeliveryResult
from leadbeast.core.config import get_settings


class SmtpNotifier:
    kind = "smtp"

    async def health(self) -> bool:
        s = get_settings()
        return bool(s.smtp_host and s.smtp_user and s.smtp_password.get_secret_value())

    async def send(self, card: AlertCard) -> DeliveryResult:
        if not await self.health():
            return DeliveryResult(kind=self.kind, ok=False, detail="no_smtp_config")
        try:
            import aiosmtplib
            from email.message import EmailMessage

            s = get_settings()
            msg = EmailMessage()
            msg["From"] = s.smtp_from or s.smtp_user
            msg["To"] = s.smtp_user
            msg["Subject"] = card.title
            msg.set_content(
                f"{card.line}\n\nPressure {card.pressure} {card.direction}\n"
                f"Class {card.klass} · {card.evidence_count} evidence · {card.detected_ago}\n"
                f"\nOpen: {card.url}\n"
            )
            await aiosmtplib.send(
                msg,
                hostname=s.smtp_host,
                port=s.smtp_port,
                username=s.smtp_user,
                password=s.smtp_password.get_secret_value(),
                start_tls=True,
            )
            return DeliveryResult(kind=self.kind, ok=True, detail="sent")
        except ImportError:
            return DeliveryResult(kind=self.kind, ok=False, detail="aiosmtplib_not_installed")
        except Exception as e:
            return DeliveryResult(kind=self.kind, ok=False, detail=f"error:{e}")
