"""per-chat managed context: running summary + pending question

One row per conversation. `summary` is the structured running summary of the
turns older than the verbatim window; `gist` an optional model-written line
(background, idle-only); `pending` the question IO is waiting on. Device-local
and derived (the summary is rebuilt from the synced messages), so it is not in
the sync wire format.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-23
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0016"
down_revision: Union[str, None] = "0015"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "conversation_contexts",
        sa.Column("conversation_id", sa.BigInteger,
                  sa.ForeignKey("conversations.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("summary", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("gist", sa.Text, nullable=False, server_default=""),
        sa.Column("covered_through", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("gist_through", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("pending", JSONB, nullable=True),
        sa.Column("pending_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("conversation_contexts")
