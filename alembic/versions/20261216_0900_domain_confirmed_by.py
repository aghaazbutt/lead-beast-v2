"""Phase 2.1: business.domain_confirmed_by precision gate

Adds a nullable text column so auto-discovered websites stay pending
operator OK until human-verified. NULL = pending, 'operator' = confirmed
by human, 'source_payload' = came in directly from Overture/OSM/CSV
payload (treated as pre-confirmed), 'merge_backfill' = enriched from a
newer SourceRecord payload via resolve_identities merge.

Backfill: every existing non-NULL business.domain that matches a
source_record.payload->>'website' gets 'source_payload' (pre-confirmed —
Overture published it, we trust that). Everything else stays NULL so the
operator can confirm.

Revision ID: e1f29b8c3a47
Revises: d4e8c7a2f1b9
Create Date: 2026-12-16 09:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'e1f29b8c3a47'
down_revision: str | None = 'd4e8c7a2f1b9'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        'business',
        sa.Column('domain_confirmed_by', sa.String(32), nullable=True),
    )
    # Backfill: trust domains that came in directly from Overture/OSM/CSV
    # source records (they're what the discovery source published, not
    # something our detectors guessed).
    op.execute("""
        UPDATE business b SET domain_confirmed_by = 'source_payload'
          FROM source_record sr
         WHERE sr.business_id = b.id
           AND b.domain IS NOT NULL
           AND b.domain_confirmed_by IS NULL
           AND sr.payload->>'website' IS NOT NULL
           AND (
             lower(regexp_replace(sr.payload->>'website', '^https?://(www\\.)?', '')) LIKE b.domain || '%'
             OR lower(regexp_replace(sr.payload->>'website', '^https?://(www\\.)?', '')) LIKE '%' || b.domain
           )
    """)


def downgrade() -> None:
    op.drop_column('business', 'domain_confirmed_by')
