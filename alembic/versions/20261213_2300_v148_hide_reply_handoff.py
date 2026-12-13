"""v1.4 §4 tables: opportunity_hide + reply_event + handoff

Revision ID: d4e8c7a2f1b9
Revises: c9f14a7e8d53
Create Date: 2026-12-13 23:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'd4e8c7a2f1b9'
down_revision: str | None = 'c9f14a7e8d53'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'opportunity_hide',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('business_id', sa.UUID(), nullable=False),
        sa.Column('reason', sa.String(length=30), nullable=False),
        sa.Column('by_user', sa.String(length=100), nullable=False, server_default='web_user'),
        sa.Column('hidden_at', postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('restored_at', postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['business_id'], ['business.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint("reason IN ('not_a_fit','already_client','duplicate')"),
    )
    op.create_index('ix_opp_hide_business', 'opportunity_hide', ['business_id'])

    op.create_table(
        'reply_event',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('business_id', sa.UUID(), nullable=False),
        sa.Column('label', sa.String(length=30), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('at', postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['business_id'], ['business.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_reply_event_business', 'reply_event', ['business_id'])

    op.create_table(
        'handoff',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('business_id', sa.UUID(), nullable=False),
        sa.Column('target', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False, server_default='queued'),
        sa.Column('external_id', sa.String(length=200), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('at', postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['business_id'], ['business.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_handoff_business', 'handoff', ['business_id'])


def downgrade() -> None:
    op.drop_index('ix_handoff_business', table_name='handoff')
    op.drop_table('handoff')
    op.drop_index('ix_reply_event_business', table_name='reply_event')
    op.drop_table('reply_event')
    op.drop_index('ix_opp_hide_business', table_name='opportunity_hide')
    op.drop_table('opportunity_hide')
