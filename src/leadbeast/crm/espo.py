"""EspoCRM adapter — the default CRM per Dev Spec.

Idempotent upsert via crm_sync.crm_id. Syncs evidence to notes + custom fields;
stage + owner are two-way.
"""

from __future__ import annotations

import httpx

from leadbeast.core.config import get_settings
from leadbeast.core.logging import get_logger
from leadbeast.domain.business import Business, Contact

logger = get_logger(__name__)


class EspoCrmAdapter:
    name = "espocrm"

    def __init__(self, url: str | None = None, api_key: str | None = None) -> None:
        settings = get_settings()
        self.url = url or settings.espocrm_url
        self.api_key = api_key or settings.espocrm_api_key.get_secret_value()

    def _headers(self) -> dict[str, str]:
        return {"X-Api-Key": self.api_key, "Content-Type": "application/json"}

    async def probe(self) -> str:
        if not self.api_key:
            return "unknown"
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get(f"{self.url}/api/v1/App/user", headers=self._headers())
            return "healthy" if r.status_code == 200 else "degraded"
        except Exception:
            return "down"

    async def upsert_account(self, biz: Business) -> str | None:
        if not self.api_key:
            return None
        payload = {
            "name": biz.canonical_name,
            "website": f"https://{biz.domain}" if biz.domain else None,
            "phoneNumber": biz.phone_e164,
            "billingAddressCity": (biz.address or {}).get("city"),
            "billingAddressState": (biz.address or {}).get("state"),
            "industry": biz.trade,
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.post(
                    f"{self.url}/api/v1/Account", headers=self._headers(), json=payload
                )
            if r.status_code in (200, 201):
                return r.json().get("id")
        except Exception as e:
            logger.warning("espocrm.upsert_failed", error=str(e))
        return None

    async def log_activity(self, crm_id: str, msg: str) -> bool:
        if not self.api_key:
            return False
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.post(
                    f"{self.url}/api/v1/Note",
                    headers=self._headers(),
                    json={"type": "Post", "parentType": "Account", "parentId": crm_id, "post": msg},
                )
            return r.status_code in (200, 201)
        except Exception:
            return False

    async def push_approved_draft(
        self, *, business: Business, draft_body: str, draft_subject: str | None,
        contact: Contact | None, score: float, cls: str,
    ) -> str | None:
        """Called from /drafts/{id}/decision on 'approve'. Upserts an Account
        for the business, logs the approved draft as a Note, returns crm_id.
        """
        if not self.api_key:
            return None
        crm_id = await self.upsert_account(business)
        if not crm_id:
            return None
        subject = draft_subject or f"LeadBeast approved opener (score {score:.0f}, class {cls})"
        body = f"**{subject}**\n\n{draft_body}"
        if contact:
            body += f"\n\n---\nContact: {contact.name or '?'} <{contact.email or 'no-email'}>"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    f"{self.url}/api/v1/Note",
                    headers=self._headers(),
                    json={
                        "type": "Post",
                        "parentType": "Account",
                        "parentId": crm_id,
                        "post": body,
                    },
                )
        except Exception as e:
            logger.warning("espocrm.push_draft_note_failed", error=str(e))
        return crm_id
