"""channel title filters

Revision ID: 9a7a02b7a0b4
Revises: 0109f2232dee
Create Date: 2026-11-07 10:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "9a7a02b7a0b4"
down_revision = "0109f2232dee"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("channel", schema=None) as batch_op:
        batch_op.add_column(sa.Column("title_include", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("title_exclude", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("channel", schema=None) as batch_op:
        batch_op.drop_column("title_exclude")
        batch_op.drop_column("title_include")
