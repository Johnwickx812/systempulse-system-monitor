"""Initial non-destructive SystemPulse schema for PostgreSQL and SQLite.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-02 23:40:00
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect

from db_schema import metadata

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    # Non-destructive creation: preserves any existing tables and rows
    metadata.create_all(bind, checkfirst=True)
    if not op.get_context().as_sql:
        insp = inspect(bind)
        if "remote_agents" in insp.get_table_names():
            cols = {c["name"] for c in insp.get_columns("remote_agents")}
            if "machine_fingerprint" not in cols:
                op.execute("ALTER TABLE remote_agents ADD COLUMN machine_fingerprint TEXT")


def downgrade() -> None:
    # Intentionally a no-op to prevent accidental loss of user or monitoring data
    pass
