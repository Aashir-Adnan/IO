from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column
from pgvector.sqlalchemy import Vector

from .base import Base

EMBED_DIM = 768  # keep in sync with config.embedding_dim; migration owns the DDL


def _new_sync_id() -> str:
    return str(uuid.uuid4())


class SyncMixin:
    """Global identity + dirty tracking for memory sync (migration 0010).
    A row is dirty when synced_at IS NULL OR updated_at > synced_at."""
    sync_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), nullable=False, unique=True,
        default=_new_sync_id, server_default=text("gen_random_uuid()"),
    )
    synced_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class LinkSyncMixin:
    synced_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


def _updated_at():
    return mapped_column(DateTime(timezone=True), server_default=func.now(),
                         onupdate=func.now(), nullable=False)



class Utterance(SyncMixin, Base):
    __tablename__ = "utterances"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)  # voice|text
    captured_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    transcription_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    resolved_intent: Mapped[str | None] = mapped_column(String(16), nullable=True)
    marker: Mapped[str | None] = mapped_column(String(32), nullable=True)
    updated_at: Mapped[dt.datetime] = _updated_at()


class Person(SyncMixin, Base):
    __tablename__ = "people"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False)
    aliases: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    embedding = mapped_column(Vector(EMBED_DIM), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Place(SyncMixin, Base):
    __tablename__ = "places"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str | None] = mapped_column(Text, nullable=True)
    aliases: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    embedding = mapped_column(Vector(EMBED_DIM), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Item(SyncMixin, Base):
    __tablename__ = "items"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str | None] = mapped_column(Text, nullable=True)
    aliases: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default=text("'{}'::text[]")
    )
    embedding = mapped_column(Vector(EMBED_DIM), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Occasion(SyncMixin, Base):
    __tablename__ = "occasions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    recurrence_rule: Mapped[str | None] = mapped_column(Text, nullable=True)
    embedding = mapped_column(Vector(EMBED_DIM), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Record(SyncMixin, Base):
    __tablename__ = "records"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(48), nullable=False)
    domain: Mapped[str | None] = mapped_column(String(24), nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    occurred_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # last day of a span ("March 6 to 12", "last weekend"); NULL for one moment/day
    ends_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str | None] = mapped_column(String(12), nullable=True)  # open|done|dropped
    completed_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    recurrence_rule: Mapped[str | None] = mapped_column(Text, nullable=True)
    assigned_by_person_id: Mapped[int | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL"), nullable=True
    )
    attributes: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    source_utterance_id: Mapped[int] = mapped_column(
        ForeignKey("utterances.id", ondelete="CASCADE"), nullable=False
    )
    embedding = mapped_column(Vector(EMBED_DIM), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Collection(SyncMixin, Base):
    """A learned descriptor for an ad-hoc personal list (movies to watch, books
    to read, gift ideas). Created the first time the extraction model flags a
    record as an item in such a list; keyed by the records.kind slug the items
    share. synonyms / item_noun feed the plan/decide prompts so the list stays
    findable. The model only *proposes* — Python (collections/registry.py) owns
    identity."""
    __tablename__ = "collections"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind_slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    item_noun: Mapped[str | None] = mapped_column(Text, nullable=True)
    synonyms: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    field_hint: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    example_record_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("records.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class RecordPerson(LinkSyncMixin, Base):
    __tablename__ = "record_people"

    record_id: Mapped[int] = mapped_column(
        ForeignKey("records.id", ondelete="CASCADE"), primary_key=True
    )
    person_id: Mapped[int] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str | None] = mapped_column(Text, nullable=True)


class RecordPlace(LinkSyncMixin, Base):
    __tablename__ = "record_places"

    record_id: Mapped[int] = mapped_column(
        ForeignKey("records.id", ondelete="CASCADE"), primary_key=True
    )
    place_id: Mapped[int] = mapped_column(
        ForeignKey("places.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str | None] = mapped_column(Text, nullable=True)


class RecordItem(LinkSyncMixin, Base):
    __tablename__ = "record_items"

    record_id: Mapped[int] = mapped_column(
        ForeignKey("records.id", ondelete="CASCADE"), primary_key=True
    )
    item_id: Mapped[int] = mapped_column(
        ForeignKey("items.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str | None] = mapped_column(Text, nullable=True)


class RecordOccasion(LinkSyncMixin, Base):
    __tablename__ = "record_occasions"

    record_id: Mapped[int] = mapped_column(
        ForeignKey("records.id", ondelete="CASCADE"), primary_key=True
    )
    occasion_id: Mapped[int] = mapped_column(
        ForeignKey("occasions.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str | None] = mapped_column(Text, nullable=True)


class OccasionPerson(LinkSyncMixin, Base):
    __tablename__ = "occasion_people"

    occasion_id: Mapped[int] = mapped_column(
        ForeignKey("occasions.id", ondelete="CASCADE"), primary_key=True
    )
    person_id: Mapped[int] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str | None] = mapped_column(Text, nullable=True)


class Conversation(SyncMixin, Base):
    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversations_last_at", "last_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[dt.datetime] = _updated_at()


class ConversationContext(Base):
    """Per-chat managed context (migration 0016): the running summary of the
    turns older than the verbatim window, and the pending question. Device-local
    and derived, so not in the sync wire format."""
    __tablename__ = "conversation_contexts"

    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True)
    summary: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict,
                                          server_default=text("'{}'::jsonb"))
    gist: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    covered_through: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0,
                                                 server_default="0")
    gist_through: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0,
                                              server_default="0")
    pending: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    pending_expires_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    updated_at: Mapped[dt.datetime] = _updated_at()


class Message(SyncMixin, Base):
    __tablename__ = "messages"
    __table_args__ = (
        Index("ix_messages_conversation_id_created_at", "conversation_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(12), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    intent: Mapped[str | None] = mapped_column(String(12), nullable=True)
    source: Mapped[str] = mapped_column(String(8), nullable=False, server_default="text")
    utterance_id: Mapped[int | None] = mapped_column(
        ForeignKey("utterances.id", ondelete="SET NULL"), nullable=True
    )
    audio_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[dt.datetime] = _updated_at()


class FileNode(Base):
    __tablename__ = "file_nodes"
    __table_args__ = (
        Index("ix_file_nodes_path_key", "path_key", unique=True),
        Index("ix_file_nodes_parent_key", "parent_key"),
        Index("ix_file_nodes_content_hash", "content_hash"),
        Index("ix_file_nodes_status", "status"),
        Index("ix_file_nodes_media_kind", "media_kind"),
        Index("ix_file_nodes_registered_root", "registered_root",
              postgresql_where=text("registered_root")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    path_key: Mapped[str] = mapped_column(Text, nullable=False)
    parent_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)  # file|dir
    mime: Mapped[str | None] = mapped_column(String(128), nullable=True)
    media_kind: Mapped[str | None] = mapped_column(String(8), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mtime: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    captured_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    registered_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    registered_root: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    indexed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    index_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    caption: Mapped[str | None] = mapped_column(Text, nullable=True)
    thumb_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    embedding = mapped_column(Vector(EMBED_DIM), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class FileChunk(Base):
    __tablename__ = "file_chunks"
    __table_args__ = (
        Index("ix_file_chunks_file_id_ord", "file_id", "ord", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    file_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("file_nodes.id", ondelete="CASCADE"), nullable=False
    )
    ord: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    token_estimate: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding = mapped_column(Vector(EMBED_DIM), nullable=False)
    tsv = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', text)", persisted=True)
    )


class FileEdge(Base):
    __tablename__ = "file_edges"
    __table_args__ = (
        Index("ix_file_edges_src_rel", "src_id", "rel"),
        Index("ix_file_edges_dst_rel", "dst_id", "rel"),
        Index("ix_file_edges_uniq", "src_id", "dst_id", "rel", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    src_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("file_nodes.id", ondelete="CASCADE"), nullable=False
    )
    dst_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("file_nodes.id", ondelete="CASCADE"), nullable=False
    )
    rel: Mapped[str] = mapped_column(String(16), nullable=False)  # contains|references
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class FileEntityLink(Base):
    __tablename__ = "file_entity_links"
    __table_args__ = (
        Index("ix_file_entity_links_uniq", "file_id", "etype", "entity_id", unique=True),
        Index("ix_file_entity_links_entity", "etype", "entity_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    file_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("file_nodes.id", ondelete="CASCADE"), nullable=False
    )
    etype: Mapped[str] = mapped_column(String(8), nullable=False)
    entity_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    mentions: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    source: Mapped[str] = mapped_column(String(8), nullable=False, server_default="summary")
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class FileCaption(Base):
    __tablename__ = "file_captions"
    __table_args__ = (
        Index("ix_file_captions_file_id_created_at", "file_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    file_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("file_nodes.id", ondelete="CASCADE"), nullable=False
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(8), nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class FileTag(Base):
    """A salient term pulled from a file's caption or summary — the fast,
    fuzzy surface layer over FileEntityLink. "me and nafay in hunza" tags a
    picture with ("Nafay", person), ("Hunza", place), ("<owner>", self),
    ("Me", self). `media_kind` is denormalised so "photos of X" is one query.
    """
    __tablename__ = "file_tags"
    __table_args__ = (
        Index("ix_file_tags_uniq", "file_id", "norm", "kind", unique=True),
        Index("ix_file_tags_norm", "norm"),
        Index("ix_file_tags_media_norm", "media_kind", "norm"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    file_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("file_nodes.id", ondelete="CASCADE"), nullable=False
    )
    term: Mapped[str] = mapped_column(Text, nullable=False)
    norm: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(String(12), nullable=False)
    media_kind: Mapped[str | None] = mapped_column(String(8), nullable=True)
    entity_etype: Mapped[str | None] = mapped_column(String(8), nullable=True)
    entity_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source: Mapped[str] = mapped_column(String(8), nullable=False, server_default="caption")
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class WebCache(Base):
    """A web-backed answer held until expires_at — a Tier-A templated reply or
    a Tier-C single-call synthesis. Keyed by normalised query + kind so a
    repeat question inside the TTL costs zero network and zero model tokens."""
    __tablename__ = "web_cache"
    __table_args__ = (
        Index("ix_web_cache_uniq", "query_norm", "kind", unique=True),
        Index("ix_web_cache_expires_at", "expires_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    query_norm: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)  # news|fact|instant
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    sources: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    tier: Mapped[str] = mapped_column(String(1), nullable=False)  # a|c
    fetched_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Tracker(Base):
    """Tier B: a labelled web source polled on an interval. Each poll writes a
    `reading` record, so "petrol today vs yesterday" is a query over memory."""
    __tablename__ = "trackers"
    __table_args__ = (
        Index("ix_trackers_norm", "norm", unique=True),
        Index("ix_trackers_enabled", "enabled", postgresql_where=text("enabled")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    norm: Mapped[str] = mapped_column(Text, nullable=False)
    domain: Mapped[str | None] = mapped_column(String(24), nullable=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    extractor: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    interval_min: Mapped[int] = mapped_column(Integer, nullable=False, server_default="720")
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    last_polled_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_unit: Mapped[str | None] = mapped_column(String(16), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# --- memory sync bookkeeping (migration 0010) ------------------------------
class SyncTombstone(Base):
    """A delete or merge of a synced row, to propagate to other devices."""
    __tablename__ = "sync_tombstones"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    table_name: Mapped[str] = mapped_column(Text, nullable=False)
    sync_id: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    merged_into: Mapped[str | None] = mapped_column(UUID(as_uuid=False), nullable=True)
    deleted_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    synced_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SyncAlias(Base):
    """A merged-away sync_id -> the surviving sync_id."""
    __tablename__ = "sync_aliases"

    alias: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True)
    canonical: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)


class SyncState(Base):
    """Per-device sync counters (own seq, last applied seq per peer, ...)."""
    __tablename__ = "sync_state"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, nullable=False)


class AgentRun(Base):
    """One multi-step agent task (system access). An audit log, not memory:
    never synced, never embedded."""
    __tablename__ = "agent_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    model: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    grants: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    started_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    ended_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    undone_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentStep(Base):
    """One tool call inside an AgentRun: what was asked, whether it ran, and a
    short digest of what came back."""
    __tablename__ = "agent_steps"
    __table_args__ = (Index("ix_agent_steps_run_seq", "run_id", "seq", unique=True),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    tool: Mapped[str] = mapped_column(Text, nullable=False)
    args: Mapped[dict] = mapped_column(JSONB, nullable=False)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    result_digest: Mapped[str] = mapped_column(Text, nullable=False, default="")
    approved_by_user: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    pre_image_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    # journal entry to reverse this step (op = create/overwrite/mkdir/move/trash)
    undo: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)


class ImportJob(Base):
    """One import of a ChatGPT / Claude / Gemini data export (migration 0013,
    io_assistant/importer/). Bookkeeping, not life memory: not synced."""
    __tablename__ = "import_jobs"
    __table_args__ = (Index("ix_import_jobs_status", "status"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    service: Mapped[str] = mapped_column(String(16), nullable=False)
    filename: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    stats: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    total_batches: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    done_batches: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    model_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    result: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    committed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    undone_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ImportBatch(Base):
    """A packed group of prefiltered sentences = one extraction call. Its
    `extraction` (an ExtractionResult dump) is the staging area."""
    __tablename__ = "import_batches"
    __table_args__ = (Index("ix_import_batches_job_seq", "job_id", "seq", unique=True),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("import_jobs.id", ondelete="CASCADE"), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    lines: Mapped[list] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(8), nullable=False, default="pending")
    extraction: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ImportRow(Base):
    """Provenance: a memory row an import created. Undo deletes these."""
    __tablename__ = "import_rows"
    __table_args__ = (Index("ix_import_rows_uniq", "job_id", "table_name", "row_id", unique=True),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("import_jobs.id", ondelete="CASCADE"), nullable=False)
    table_name: Mapped[str] = mapped_column(String(32), nullable=False)
    row_id: Mapped[int] = mapped_column(BigInteger, nullable=False)


from .sync_hooks import install as _install_sync_hooks  # noqa: E402

# Life memory that syncs across devices. Agent runs, the file index and caches
# deliberately stay off this list.
SYNCED_CLASSES = (
    Utterance, Person, Place, Item, Occasion, Record, Collection, Conversation, Message,
)
_install_sync_hooks(SYNCED_CLASSES, SyncTombstone)


# ── offline face library (migration 0015) ───────────────────────────────────
# Device-local, like embeddings and the file index: none of these tables is in
# sync/codec.py, and nothing here is exported. Face embeddings are SFace's own
# 128-d vectors — a separate model from the text embedder, so FACE_DIM is NOT
# config.embedding_dim.
FACE_DIM = 128


class FaceSettings(Base):
    """One row: the master switch."""
    __tablename__ = "face_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class FaceFolder(Base):
    """A registered folder the user opted in to face analysis."""
    __tablename__ = "face_folders"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    path_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    enabled_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FaceCluster(Base):
    """One person-in-photos group. `vec_sum` is the unnormalised sum of member
    embeddings (centroid = vec_sum / |vec_sum|). Naming links it to `people`."""
    __tablename__ = "face_clusters"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    person_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("people.id", ondelete="SET NULL"), nullable=True)
    hidden: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    n_faces: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    vec_sum = mapped_column(Vector(FACE_DIM), nullable=False)
    cover_face_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class FaceFile(Base):
    """Ledger of analysed photos: unchanged content_hash ⇒ never re-analysed."""
    __tablename__ = "face_files"

    file_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("file_nodes.id", ondelete="CASCADE"), primary_key=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    n_faces: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    analysed_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Face(Base):
    __tablename__ = "faces"
    __table_args__ = (Index("ix_faces_file_id", "file_id"), Index("ix_faces_cluster_id", "cluster_id"))

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    file_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("file_nodes.id", ondelete="CASCADE"), nullable=False)
    x: Mapped[int] = mapped_column(Integer, nullable=False)
    y: Mapped[int] = mapped_column(Integer, nullable=False)
    w: Mapped[int] = mapped_column(Integer, nullable=False)
    h: Mapped[int] = mapped_column(Integer, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    sharpness: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    embedding = mapped_column(Vector(FACE_DIM), nullable=False)
    crop_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    cluster_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("face_clusters.id", ondelete="SET NULL"), nullable=True)
    # user moved it here: automatic passes never move it again
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FaceExclusion(Base):
    """Cannot-link: "this face is not that person" — never assigned (or merged)
    into `cluster_id` again."""
    __tablename__ = "face_exclusions"

    face_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("faces.id", ondelete="CASCADE"), primary_key=True)
    cluster_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("face_clusters.id", ondelete="CASCADE"), primary_key=True)
