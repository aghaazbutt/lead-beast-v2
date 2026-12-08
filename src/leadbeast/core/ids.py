"""UUIDv7 primary keys per Dev Spec §5 — monotonic, index-friendly.

uuid-utils provides native UUIDv7. All domain models use these.
"""

from __future__ import annotations

from uuid import UUID

import uuid_utils


def new_id() -> UUID:
    """Generate a new UUIDv7 (time-ordered)."""
    # uuid_utils returns its own UUID type; cast to stdlib UUID for SQLAlchemy / Pydantic
    return UUID(str(uuid_utils.uuid7()))
