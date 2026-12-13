"""agent undo: agent_steps.undo journal + agent_runs.undone_at

Phase 2 of the system-access loop (writes). Each write step records how to
reverse it; "undo run" walks those backwards. Still audit, not memory.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-13
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0012"
down_revision: Union[str, None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("agent_steps", sa.Column("undo", JSONB(), nullable=True))
    op.add_column("agent_runs", sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_runs", "undone_at")
    op.drop_column("agent_steps", "undo")
