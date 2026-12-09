"""call_log for dialer board

Revision ID: 43b22975d631
Revises: 20261208_1100
Create Date: 2026-12-09 08:36:56.069310+00:00

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '43b22975d631'
down_revision: str | None = '20261208_1100'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'call_log',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('business_id', sa.UUID(), nullable=False),
        sa.Column('contact_id', sa.UUID(), nullable=True),
        sa.Column('draft_id', sa.UUID(), nullable=True),
        sa.Column('user_id', sa.String(length=100), nullable=False),
        sa.Column('outcome', sa.String(length=32), nullable=False),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('duration_sec', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('called_at', postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['business_id'], ['business.id']),
        sa.ForeignKeyConstraint(['contact_id'], ['contact.id']),
        sa.ForeignKeyConstraint(['draft_id'], ['outreach_draft.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_call_log_business_called', 'call_log',
        ['business_id', sa.text('called_at DESC')],
    )


def downgrade() -> None:
    op.drop_index('ix_call_log_business_called', table_name='call_log')
    op.drop_table('call_log')
