"""customer_record (M11)

Revision ID: a7c01f2e9b31
Revises: 43b22975d631
Create Date: 2026-12-10 11:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'a7c01f2e9b31'
down_revision: str | None = '43b22975d631'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'customer_record',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('business_id', sa.UUID(), nullable=False),
        sa.Column('offer_id', sa.UUID(), nullable=True),
        sa.Column('status', sa.String(length=32), nullable=False, server_default='active'),
        sa.Column('monthly_fee', sa.Float(), nullable=True),
        sa.Column('started_at', postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('created_at', postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['business_id'], ['business.id']),
        sa.ForeignKeyConstraint(['offer_id'], ['offer.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('business_id'),
    )


def downgrade() -> None:
    op.drop_table('customer_record')
