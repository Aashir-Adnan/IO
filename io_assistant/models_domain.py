from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from io_assistant.resolve.dates import to_local

Intent = Literal["store", "query", "file", "agent", "mail", "coding", "unknown"]
AnswerShape = Literal["text", "markdown", "diagram"]
Domain = Literal[
    "social", "job", "home", "health", "finance", "learning", "errand", "other"
]

_DOMAIN_VALUES: set[str] = {
    "social", "job", "home", "health", "finance", "learning", "errand", "other",
}


class Utterance(BaseModel):
    text: str
    source: Literal["voice", "text"]
    captured_at: datetime
    transcription_confidence: float | None = None


class ExtractedPerson(BaseModel):
    name: str
    aliases: list[str] = Field(default_factory=list)
    confidence: float


class ExtractedPlace(BaseModel):
    name: str
    aliases: list[str] = Field(default_factory=list)
    confidence: float


class ExtractedItem(BaseModel):
    name: str
    aliases: list[str] = Field(default_factory=list)
    confidence: float


class ExtractedOccasion(BaseModel):
    name: str
    date_phrase: str | None = None
    confidence: float


class ExtractedCollection(BaseModel):
    """The model's *proposal* for an ad-hoc personal list this record belongs to
    (movies to watch, books to read, gift ideas). Python owns identity — see
    io_assistant/collections/registry.py."""
    name: str
    item_noun: str | None = None
    synonyms: list[str] = Field(default_factory=list)
    checkable: bool = False


class ExtractedRecord(BaseModel):
    kind: str
    domain: str | None = None
    title: str
    body: str | None = None
    when_phrase: str | None = None
    due_phrase: str | None = None
    recurrence_phrase: str | None = None
    status: Literal["open", "done", "dropped"] | None = None
    assigned_by: str | None = None
    people: list[str] = Field(default_factory=list)
    places: list[str] = Field(default_factory=list)
    items: list[str] = Field(default_factory=list)
    occasions: list[str] = Field(default_factory=list)
    attributes: dict = Field(default_factory=dict)
    collection: ExtractedCollection | None = None
    confidence: float


class ExtractionResult(BaseModel):
    people: list[ExtractedPerson] = Field(default_factory=list)
    places: list[ExtractedPlace] = Field(default_factory=list)
    items: list[ExtractedItem] = Field(default_factory=list)
    occasions: list[ExtractedOccasion] = Field(default_factory=list)
    records: list[ExtractedRecord] = Field(default_factory=list)


# --- the unified "decide" plan --------------------------------------------------
# One turn → one Plan → an ordered list of Steps. Today the split-mode planner
# always emits exactly one step (mirrors route+extract); the combined planner
# (backend.decide) may emit several. See docs/superpowers/specs/
# 2026-09-09-unified-decide-pipeline-design.md.

StepKind = Literal["store", "query", "file", "action", "unknown"]


class Step(BaseModel):
    kind: StepKind
    # kind == "store": the extraction to persist (None → extraction failed)
    extraction: "ExtractionResult | None" = None
    # kind == "query" / "file": the (possibly lightly-rewritten) request text
    question: str | None = None
    # kind == "action": a capability slug from io_assistant.actions.registry
    action: str | None = None
    args: dict = Field(default_factory=dict)


class Plan(BaseModel):
    steps: list[Step] = Field(default_factory=list)
    reply_hint: str | None = None   # optional phrasing seed for the responder


# --- structured cards returned alongside a turn's prose -----------------------

class EntityRef(BaseModel):
    etype: Literal["person", "place", "item", "occasion"]
    id: int
    name: str


class RecordCard(BaseModel):
    type: Literal["record"] = "record"
    record_id: int
    kind: str
    domain: str | None = None
    title: str
    entities: list[EntityRef] = Field(default_factory=list)
    when: datetime | None = None
    due: datetime | None = None
    ends: datetime | None = None
    status: str | None = None

    _local = field_validator("when", "due", "ends")(lambda v: to_local(v))


class TaskListItem(BaseModel):
    record_id: int
    title: str
    status: str | None = None
    due: datetime | None = None

    _local = field_validator("due")(lambda v: to_local(v))


class TaskListCard(BaseModel):
    type: Literal["tasklist"] = "tasklist"
    items: list[TaskListItem] = Field(default_factory=list)
    more: int = 0          # matches beyond `items` (the card shows the first few)


class CollectionCard(BaseModel):
    type: Literal["collection"] = "collection"
    name: str
    item_noun: str | None = None
    kind_slug: str
    checkable: bool = False
    items: list[TaskListItem] = Field(default_factory=list)
    more: int = 0


class SourcesCard(BaseModel):
    type: Literal["sources"] = "sources"
    record_ids: list[int] = Field(default_factory=list)
    count: int = 0
    labels: list[str] = Field(default_factory=list)


class FileHit(BaseModel):
    path: str
    title: str | None = None
    why: str
    media_kind: str | None = None


class FilesCard(BaseModel):
    type: Literal["files"] = "files"
    hits: list[FileHit] = Field(default_factory=list)
    searched: int = 0


class GalleryItem(BaseModel):
    path: str
    media_kind: str                 # image | video | audio | doc | file
    thumb_url: str | None = None
    raw_url: str
    has_thumb: bool = False
    caption: str | None = None
    entities: list[EntityRef] = Field(default_factory=list)
    captured_at: datetime | None = None
    size_bytes: int | None = None
    indexed: bool = True


class GalleryCard(BaseModel):
    type: Literal["gallery"] = "gallery"
    folder_path: str
    count: int = 0
    items: list[GalleryItem] = Field(default_factory=list)


class WebSource(BaseModel):
    title: str
    url: str


class WebCard(BaseModel):
    type: Literal["web"] = "web"
    tier: str                       # a | c | cache
    kind: str                       # news | fact | instant
    sources: list[WebSource] = Field(default_factory=list)
    cached: bool = False


class GalaxyThemeCard(BaseModel):
    """A planet was restyled from chat; the UI shows a swatch + "Open galaxy"
    and an open galaxy view re-reads its themes."""
    type: Literal["galaxy_theme"] = "galaxy_theme"
    planet: str
    label: str
    theme: dict


class CodingCard(BaseModel):
    """A Claude Code handoff. The UI polls GET /coding/jobs/{job_id} for its
    live state (step, files, elapsed, diff stat); the card only names it."""
    type: Literal["coding"] = "coding"
    job_id: str
    project: str
    branch: str
    work: str


class MailFileItem(BaseModel):
    name: str
    size: int = 0
    mime: str = ""
    risky: str | None = None
    message_id: str = ""
    attachment_id: str = ""
    saved_path: str | None = None
    note: str | None = None           # "saved as invoice (1).pdf", "too large", …


class MailFilesCard(BaseModel):
    """Attachments of a mail turn: `available` (chips with a download button),
    `saved` (what was written and where), `outgoing` (files about to be sent,
    shown on the send gate)."""
    type: Literal["mail_files"] = "mail_files"
    mode: Literal["available", "saved", "outgoing"]
    items: list[MailFileItem] = Field(default_factory=list)
    folder: str | None = None
    subject: str | None = None


class ConnectCard(BaseModel):
    """A feature is unavailable: one button to connect it (see connect.py)."""
    type: Literal["connect"] = "connect"
    feature: Literal["gmail", "drive"]
    state: Literal["not_set_up", "not_connected", "reconnect"]
    label: str
    why: str = ""
    act: Literal["connect", "settings"]


Card = (
    RecordCard | TaskListCard | CollectionCard | SourcesCard | FilesCard
    | GalleryCard | WebCard | GalaxyThemeCard | CodingCard | MailFilesCard | ConnectCard
)


_KIND_ALIASES = {
    "todo": "task", "to_do": "task", "task_reminder": "task",
    "reminder": "task", "reminders": "task",
    "chores": "chore",
}


def normalize_kind(raw: str) -> str:
    s = (raw or "").lower()
    s = re.sub(r"[ \-]", "_", s)
    s = re.sub(r"[^a-z0-9_]", "", s)
    s = re.sub(r"_+", "_", s)
    s = s.strip("_")
    s = s[:48]
    s = s.strip("_")
    s = _KIND_ALIASES.get(s, s)
    return s or "note"


def normalize_domain(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.lower().strip()
    if not s:
        return None
    if s in _DOMAIN_VALUES:
        return s
    return "other"
