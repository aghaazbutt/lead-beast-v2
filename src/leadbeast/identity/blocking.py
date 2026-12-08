"""Blocking keys per Dev Spec §11 step 2.

Keeps comparisons near linear: only compare records that share at least one
strong key. Match keys: same phone E.164, same domain, same postcode + first
name token.
"""

from __future__ import annotations

from leadbeast.identity.normalize import Normalized


def blocking_keys(n: Normalized) -> set[str]:
    """All the keys this record would be found by. Union → candidate pool."""
    keys: set[str] = set()
    if n.phone_e164:
        keys.add(f"phone:{n.phone_e164}")
    if n.domain:
        keys.add(f"domain:{n.domain}")
    if n.postcode and n.first_token:
        keys.add(f"zip_tok:{n.postcode}:{n.first_token}")
    return keys


def share_block(a: Normalized, b: Normalized) -> bool:
    return bool(blocking_keys(a) & blocking_keys(b))
