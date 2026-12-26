from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

__all__ = [
    "UtteranceIn",
    "UtteranceOut",
    "TurnResponse",
    "VoiceOut",
    "HealthOut",
    "VoiceHealthOut",
    "MessageOut",
    "ConversationOut",
    "ConversationSummary",
    "NewConversationOut",
    "FileRegisterIn",
    "FileRegisterOut",
    "FilesListOut",
    "FileForgetIn",
    "FileForgetOut",
    "FileReindexIn",
    "FileReindexOut",
    "FileContentOut",
    "FileOpenIn",
    "CaptionIn",
    "CaptionConfirmIn",
    "CaptionOut",
]


class UtteranceIn(BaseModel):
    text: str
    source: Literal["text", "voice"] = "text"
    confirm_token: str | None = None
    conversation_id: int | None = None


class UtteranceOut(BaseModel):
    """Deprecated — the voice CLI client still constructs this until Plan 5
    Task 8 rewrites `io listen` onto POST /voice."""
    intent: str
    message: str
    pending_token: str | None = None
    stored: bool = False


class TurnResponse(BaseModel):
    kind: str                       # answer | ack | gate | unknown | error
    intent: str
    text: str
    shape: str = "text"
    cards: list[dict] = Field(default_factory=list)
    pending_token: str | None = None
    gate_kind: str | None = None       # "confirm_done" = yes/no "Did you finish X?"
    ask_open: bool = False             # IO asked a question and the next message answers it (the voice flow listens again)
    conversation_id: int
    conversation_title: str | None = None
    message_id: int
    audio_b64: str | None = None
    cached: bool = False            # answered from the cache (instant, no model call)


class VoiceOut(TurnResponse):
    stream_audio: bool = False      # speak="stream": fetch the speech from /voice/speak
    transcript: str = ""
    transcript_confidence: float | None = None


class HealthOut(BaseModel):
    ok: bool
    database: bool
    backend_provider: str


class VoiceHealthOut(BaseModel):
    whisper: bool
    tts: bool                       # the Kokoro voice is downloaded
    voice: str
    reason: str | None = None
    tts_note: str | None = None     # why speech is unavailable, in one plain line


class MessageOut(BaseModel):
    id: int
    role: str
    text: str
    kind: str | None = None
    intent: str | None = None
    source: str = "text"
    created_at: str


class ConversationOut(BaseModel):
    conversation_id: int
    messages: list[MessageOut]


class ConversationSummary(BaseModel):
    id: int
    title: str | None = None
    last_at: str
    message_count: int


class NewConversationOut(BaseModel):
    conversation_id: int


class RecordEditIn(BaseModel):
    title: str | None = None
    kind: str | None = None
    domain: str | None = None
    status: Literal["open", "done", "dropped"] | None = None
    when_phrase: str | None = None   # re-grounded; "" clears the date


class FileRegisterIn(BaseModel):
    path: str


class FileRegisterOut(BaseModel):
    root: str
    discovered: int
    skipped: list[str] = Field(default_factory=list)


class FilesListOut(BaseModel):
    enabled: bool
    roots: list[dict] = Field(default_factory=list)


class FileForgetIn(BaseModel):
    path: str


class FileForgetOut(BaseModel):
    forgotten: int


class FileReindexIn(BaseModel):
    path: str | None = None


class FileReindexOut(BaseModel):
    queued: int


class FileContentOut(BaseModel):
    path: str
    title: str | None = None
    text: str


class MailAttachmentIn(BaseModel):
    message_id: str = Field(max_length=128)
    attachment_id: str = Field(default="", max_length=2048)
    name: str = Field(default="", max_length=255)    # for tiny parts that have no attachment id


class FileOpenIn(BaseModel):
    path: str | None = None
    phrase: str | None = None


class CaptionIn(BaseModel):
    path: str
    text: str
    source: str = "text"


class CaptionConfirmIn(BaseModel):
    pending_token: str


class CaptionOut(BaseModel):
    caption: str
    entities: list[dict] = Field(default_factory=list)
    gated: bool = False
    reasons: list[str] = Field(default_factory=list)
    pending_token: str | None = None


class WakeIn(BaseModel):
    enabled: bool
class PhoneCompleteIn(BaseModel):
    """POST /phone/complete: one prompt the paired phone rendered."""
    system: str = Field(max_length=50_000)
    user: str = Field(max_length=200_000)
    json_: bool = Field(False, alias="json")
