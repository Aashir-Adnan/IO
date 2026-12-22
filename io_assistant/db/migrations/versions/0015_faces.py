"""offline face library: folders, clusters, faces, constraints

Device-local tables (never synced or exported). Face embeddings are SFace's
128-d vectors, independent of config.embedding_dim. No ANN index: clustering
compares a face to a few hundred centroids in Python.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-22
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "0015"
down_revision: Union[str, None] = "0014"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DIM = 128
_NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "face_settings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_NOW),
    )
    op.create_table(
        "face_folders",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("path", sa.Text, nullable=False),
        sa.Column("path_key", sa.Text, nullable=False, unique=True),
        sa.Column("enabled_at", sa.DateTime(timezone=True), server_default=_NOW),
    )
    op.create_table(
        "face_clusters",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("person_id", sa.BigInteger, sa.ForeignKey("people.id", ondelete="SET NULL")),
        sa.Column("hidden", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("n_faces", sa.Integer, nullable=False, server_default="0"),
        sa.Column("vec_sum", Vector(DIM), nullable=False),
        sa.Column("cover_face_id", sa.BigInteger),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_NOW),
    )
    op.create_table(
        "face_files",
        sa.Column("file_id", sa.BigInteger, sa.ForeignKey("file_nodes.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("content_hash", sa.String(64)),
        sa.Column("n_faces", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error", sa.Text),
        sa.Column("analysed_at", sa.DateTime(timezone=True), server_default=_NOW),
    )
    op.create_table(
        "faces",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("file_id", sa.BigInteger, sa.ForeignKey("file_nodes.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("x", sa.Integer, nullable=False),
        sa.Column("y", sa.Integer, nullable=False),
        sa.Column("w", sa.Integer, nullable=False),
        sa.Column("h", sa.Integer, nullable=False),
        sa.Column("score", sa.Float, nullable=False),
        sa.Column("sharpness", sa.Float, nullable=False, server_default="0"),
        sa.Column("embedding", Vector(DIM), nullable=False),
        sa.Column("crop_path", sa.Text),
        sa.Column("cluster_id", sa.BigInteger,
                  sa.ForeignKey("face_clusters.id", ondelete="SET NULL")),
        sa.Column("locked", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW),
    )
    op.create_index("ix_faces_file_id", "faces", ["file_id"])
    op.create_index("ix_faces_cluster_id", "faces", ["cluster_id"])
    op.create_table(
        "face_exclusions",
        sa.Column("face_id", sa.BigInteger, sa.ForeignKey("faces.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("cluster_id", sa.BigInteger, sa.ForeignKey("face_clusters.id", ondelete="CASCADE"),
                  primary_key=True),
    )


def downgrade() -> None:
    for t in ("face_exclusions", "faces", "face_files", "face_clusters",
              "face_folders", "face_settings"):
        op.drop_table(t)
