"""imports: import_jobs + import_batches (staging) + import_rows (provenance)

Importing a ChatGPT / Claude / Gemini data export
(io_assistant/importer/). A job holds the parsed, prefiltered sentences as
batches; the background worker fills each batch's `extraction` (the staging
area the preview reads). Committing writes through persist_store and lists
every row it created in import_rows, so "Undo import" deletes exactly those.
Bookkeeping, not life memory: not synced, never embedded.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-14
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0013"
down_revision: Union[str, None] = "0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "import_jobs",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("service", sa.String(16), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False, server_default=""),
        # running | ready | committed | undone | cancelled | failed
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("stats", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("total_batches", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("done_batches", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("model_calls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("result", JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_import_jobs_status", "import_jobs", ["status"])
    op.create_table(
        "import_batches",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("job_id", sa.BigInteger(),
                  sa.ForeignKey("import_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("lines", JSONB(), nullable=False),          # [{"text", "at"}]
        sa.Column("status", sa.String(8), nullable=False, server_default="pending"),
        sa.Column("extraction", JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
    )
    op.create_index("ix_import_batches_job_seq", "import_batches", ["job_id", "seq"], unique=True)
    op.create_table(
        "import_rows",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("job_id", sa.BigInteger(),
                  sa.ForeignKey("import_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("table_name", sa.String(32), nullable=False),
        sa.Column("row_id", sa.BigInteger(), nullable=False),
    )
    op.create_index("ix_import_rows_uniq", "import_rows",
                    ["job_id", "table_name", "row_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_import_rows_uniq", table_name="import_rows")
    op.drop_table("import_rows")
    op.drop_index("ix_import_batches_job_seq", table_name="import_batches")
    op.drop_table("import_batches")
    op.drop_index("ix_import_jobs_status", table_name="import_jobs")
    op.drop_table("import_jobs")
