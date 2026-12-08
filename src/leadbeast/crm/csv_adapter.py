"""CSV CRM adapter — writes exported lead rows to a file.

Simplest possible CRM target. Useful for operators who don't run EspoCRM.
Idempotent via the crm_sync table.
"""

from __future__ import annotations

import csv
from pathlib import Path
from uuid import UUID

from leadbeast.domain.business import Business, Contact
from leadbeast.domain.score import ScoreResult


class CsvCrmAdapter:
    name = "csv"

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            with self.path.open("w", newline="", encoding="utf-8") as fh:
                csv.writer(fh).writerow([
                    "business_id", "name", "domain", "phone", "email",
                    "class", "score", "need", "ability", "timing", "reach",
                ])

    async def probe(self) -> str:
        return "healthy"

    async def upsert_business(self, biz: Business, snap: ScoreResult, contact: Contact | None) -> str:
        with self.path.open("a", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerow([
                str(biz.id), biz.canonical_name, biz.domain or "", biz.phone_e164 or "",
                contact.email if contact else "",
                snap.cls, snap.total, snap.need, snap.ability, snap.timing, snap.reach,
            ])
        return str(biz.id)
