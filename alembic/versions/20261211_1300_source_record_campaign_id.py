"""source_record.campaign_id + index

Revision ID: b8d02f3e9c42
Revises: a7c01f2e9b31
Create Date: 2026-12-11 13:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'b8d02f3e9c42'
down_revision: str | None = 'a7c01f2e9b31'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        'source_record',
        sa.Column('campaign_id', sa.UUID(), nullable=True),
    )
    op.create_foreign_key(
        'fk_source_record_campaign',
        'source_record', 'campaign',
        ['campaign_id'], ['id'],
    )
    op.create_index(
        'ix_source_record_campaign_id',
        'source_record', ['campaign_id'],
    )


def downgrade() -> None:
    op.drop_index('ix_source_record_campaign_id', table_name='source_record')
    op.drop_constraint('fk_source_record_campaign', 'source_record', type_='foreignkey')
    op.drop_column('source_record', 'campaign_id')
