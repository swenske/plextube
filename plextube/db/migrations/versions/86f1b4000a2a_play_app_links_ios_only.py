"""play button: the Plex app only on iPhone and iPad

Revision ID: 86f1b4000a2a
Revises: 86f4bd514b6c
Create Date: 2026-11-07 12:00:00.000000

The "phones and tablets" choice is gone (the Android app opens plex:// and intent:// links on its
home screen): its closest remaining choice is "iPhone and iPad".
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "86f1b4000a2a"
down_revision = "86f4bd514b6c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().execute(
        sa.text("UPDATE setting SET value = :new WHERE key = 'play_app_links' AND value = :old"),
        {"new": '"ios"', "old": '"mobile"'},
    )


def downgrade() -> None:
    pass
