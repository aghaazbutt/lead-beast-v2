"""Cited extraction — Dev Spec §11.

An AI extraction MUST include the exact source span the value came from, or the
event is rejected. Enforced by the EvidenceEvent model constructor and the DB
check constraint.
"""

from __future__ import annotations

from dataclasses import dataclass

from leadbeast.ai.client import ModelClient, get_model_client
from leadbeast.core.logging import get_logger

logger = get_logger(__name__)


@dataclass
class ExtractedField:
    field: str
    value: str
    span: str  # must be a verbatim substring of the source text


_PROMPT_TEMPLATE = """\
You are extracting structured facts from a business's web page.

For each requested field below, find the EXACT verbatim text span from the
source that supports it. If you cannot find a span, OMIT the field.

Source text (between ---):
---
{source}
---

Fields to extract (output JSON with {{"extractions": [{{"field": "...", "value": "...", "span": "..."}}]}}):
{fields}

RULES:
- "span" MUST be a verbatim substring of the source text above. Do not paraphrase.
- Keep spans short (under 200 characters).
- If a field cannot be found, omit it.
"""


async def extract_fields(
    *, source_text: str, fields: list[str], client: ModelClient | None = None
) -> list[ExtractedField]:
    """Run cited extraction. Drops any extraction whose span is not in the source."""
    client = client or get_model_client()
    prompt = _PROMPT_TEMPLATE.format(
        source=source_text[:8000],  # cap for model context
        fields="\n".join(f"- {f}" for f in fields),
    )
    try:
        data = await client.json(prompt, max_tokens=1024)
    except Exception as e:
        logger.warning("extract.ai_failed", error=str(e))
        return []
    out: list[ExtractedField] = []
    for item in data.get("extractions", []):
        field = item.get("field")
        value = item.get("value")
        span = item.get("span")
        if not (field and value and span):
            continue
        if span not in source_text:
            logger.info("extract.dropped_uncited", field=field, span=span[:80])
            continue
        out.append(ExtractedField(field=str(field), value=str(value), span=str(span)))
    return out
