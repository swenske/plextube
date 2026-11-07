"""play button: no app link on computers

Revision ID: 86f4bd514b6c
Revises: 9a7a02b7a0b4
Create Date: 2026-11-07 11:00:00.000000

The "every device" choice is gone (the Plex desktop app opens plex:// links on its home screen):
its closest remaining choice is "phones and tablets".
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "86f4bd514b6c"
down_revision = "9a7a02b7a0b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().execute(
        sa.text("UPDATE setting SET value = :new WHERE key = 'play_app_links' AND value = :old"),
        {"new": '"mobile"', "old": '"all"'},
    )


def downgrade() -> None:
    pass
