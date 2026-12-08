"""crt.sh — Certificate Transparency Logs (S40).

Given a domain, returns every TLS certificate ever issued for it (subdomains,
organization, dates). Signals: domain health, subdomain discovery for enrichment.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from leadbeast.core.config import get_settings
from leadbeast.sources.base import BaseSource, SourceQuery, SourceRecord


class CrtShSource(BaseSource):
    name = "crt_sh"
    source_id = "S40"
    cost_per_unit_cents = 0.0

    _URL = "https://crt.sh/"

    async def fetch(self, query: SourceQuery) -> AsyncIterator[SourceRecord]:
        domain = (query.area or "").strip()  # we overload `area` to accept a domain
        if not domain or "." not in domain:
            return
        params = {"q": f"%.{domain}", "output": "json"}
        async with httpx.AsyncClient(
            timeout=30.0, headers={"User-Agent": get_settings().user_agent}
        ) as client:
            try:
                resp = await client.get(self._URL, params=params)
                if resp.status_code != 200:
                    return
                data = resp.json()
            except (httpx.HTTPError, ValueError):
                return

        seen: set[str] = set()
        for cert in data[: query.limit]:
            cn = cert.get("common_name") or cert.get("name_value") or ""
            if not cn or cn in seen:
                continue
            seen.add(cn)
            yield SourceRecord(
                source=self.source_id,
                external_id=f"crt:{cert.get('id')}",
                payload={
                    "domain": cn,
                    "issuer": cert.get("issuer_name"),
                    "not_before": cert.get("not_before"),
                    "not_after": cert.get("not_after"),
                    "ct_entry": cert,
                },
            )
