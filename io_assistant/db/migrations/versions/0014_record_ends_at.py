"""records.ends_at: the last day of a span

A record can cover a span — "on vacation from March 6th to March 12th",
"last weekend", "in November". occurred_at / due_at keep the start; ends_at
holds the end (NULL for a single moment or day). Grounded deterministically by
resolve/dates.py; the model never computes it.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-19
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: Union[str, None] = "0013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("records", sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("records", "ends_at")
