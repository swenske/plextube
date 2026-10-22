"""slower YouTube throttling defaults

Revision ID: 0109f2232dee
Revises: 74ba5cf886da
Create Date: 2026-10-22 10:00:00.000000

The Settings form saves every field, so most installs store the old defaults as if they had been
chosen: move the values still equal to an old default to the new one, keep the others.
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "0109f2232dee"
down_revision = "74ba5cf886da"
branch_labels = None
depends_on = None

# key: (old default, new default)
_CHANGED = {
    "sleep_requests": (1.0, 3.0),
    "sleep_interval": (2, 10),
    "max_sleep_interval": (6, 20),
}


def upgrade() -> None:
    conn = op.get_bind()
    for key, (old, new) in _CHANGED.items():
        value = conn.execute(sa.text("SELECT value FROM setting WHERE key = :key"), {"key": key}).scalar()
        try:
            stored = json.loads(value) if value is not None else None
        except ValueError:
            continue
        if stored == old:
            conn.execute(
                sa.text("UPDATE setting SET value = :value WHERE key = :key"),
                {"key": key, "value": json.dumps(new)},
            )


def downgrade() -> None:
    pass
