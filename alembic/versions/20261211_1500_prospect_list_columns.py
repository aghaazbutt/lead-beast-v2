"""prospect_list_upload + row extra columns for CSV import

Revision ID: c9f14a7e8d53
Revises: b8d02f3e9c42
Create Date: 2026-12-11 15:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'c9f14a7e8d53'
down_revision: str | None = 'b8d02f3e9c42'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('prospect_list_upload', sa.Column('label', sa.String(length=300), nullable=True))
    op.add_column('prospect_list_upload', sa.Column('total_rows', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('prospect_list_upload', sa.Column('created_at', postgresql.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text('now()')))

    op.add_column('prospect_list_row', sa.Column('name', sa.String(length=300), nullable=True))
    op.add_column('prospect_list_row', sa.Column('phone', sa.String(length=50), nullable=True))
    op.add_column('prospect_list_row', sa.Column('city', sa.String(length=200), nullable=True))
    op.add_column('prospect_list_row', sa.Column('state', sa.String(length=100), nullable=True))
    op.add_column('prospect_list_row', sa.Column('trade', sa.String(length=100), nullable=True))
    op.add_column('prospect_list_row', sa.Column('status', sa.String(length=32), nullable=False, server_default='pending'))


def downgrade() -> None:
    op.drop_column('prospect_list_row', 'status')
    op.drop_column('prospect_list_row', 'trade')
    op.drop_column('prospect_list_row', 'state')
    op.drop_column('prospect_list_row', 'city')
    op.drop_column('prospect_list_row', 'phone')
    op.drop_column('prospect_list_row', 'name')
    op.drop_column('prospect_list_upload', 'created_at')
    op.drop_column('prospect_list_upload', 'total_rows')
    op.drop_column('prospect_list_upload', 'label')
