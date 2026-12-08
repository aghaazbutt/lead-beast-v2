"""Initial consolidated schema — all Phase 1 + §19–§30 tables.

This single migration creates everything the first ship needs. Follow-ups will be
small additive migrations.

Revision ID: 20261208_1100
Revises:
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers
revision: str = "20261208_1100"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 0. Extensions
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")  # for gen_random_uuid()

    # Simpler approach: create tables using the SQLAlchemy metadata.
    # This keeps the migration single-source-of-truth with core/models.py.
    from leadbeast.core.models import Base

    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)

    # Create the evidence_current view used by scoring
    op.execute(
        """
        CREATE OR REPLACE VIEW evidence_current AS
        SELECT DISTINCT ON (business_id, signal)
            business_id, signal, state, value, source, source_url, span,
            observed_at, detector, detector_version, confidence
        FROM evidence_event
        WHERE id NOT IN (
            SELECT supersedes_id FROM evidence_event WHERE supersedes_id IS NOT NULL
        )
        ORDER BY business_id, signal, observed_at DESC
        """
    )


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS evidence_current")
    from leadbeast.core.models import Base

    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
