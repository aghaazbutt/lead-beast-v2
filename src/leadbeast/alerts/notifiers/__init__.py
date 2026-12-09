"""Notifier adapters — ntfy, telegram, smtp, inapp (Dev Spec §20.5)."""

from leadbeast.alerts.notifiers.base import Notifier, deliver
from leadbeast.alerts.notifiers.inapp import InAppNotifier
from leadbeast.alerts.notifiers.ntfy import NtfyNotifier
from leadbeast.alerts.notifiers.smtp import SmtpNotifier
from leadbeast.alerts.notifiers.telegram import TelegramNotifier

__all__ = ["InAppNotifier", "Notifier", "NtfyNotifier", "SmtpNotifier", "TelegramNotifier", "deliver"]
