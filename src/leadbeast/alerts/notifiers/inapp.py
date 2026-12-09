"""In-app notifier — always-on, writes to the panic_alert table."""

from __future__ import annotations

from leadbeast.alerts.card import AlertCard
from leadbeast.alerts.notifiers.base import DeliveryResult


class InAppNotifier:
    kind = "inapp"

    async def health(self) -> bool:
        return True

    async def send(self, card: AlertCard) -> DeliveryResult:
        # Actual DB write happens in the evaluator — this notifier just confirms the
        # in-app channel is "always on" so the delivery loop never falls through.
        return DeliveryResult(kind=self.kind, ok=True, detail="inbox")
