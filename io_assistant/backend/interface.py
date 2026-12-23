from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable

from io_assistant.models_domain import AnswerShape, ExtractionResult, Intent

__all__ = ["Backend", "BackendParseError", "parse_split", "render_context"]


class ModelCallPreempted(Exception):
    """A background (import) model call was aborted because a chat turn
    started: the work is retried later, never counted as a failure."""


class BackendParseError(Exception):
    """Raised by any backend when the model's extract output can't be parsed
    into an ExtractionResult. Single shared class; re-exported by local.py."""


def render_context(context: str | None) -> str:
    """Prompt fragment for the recent-conversation block. Empty when no context."""
    return f"Recent conversation:\n{context}\n\n" if context else ""


def parse_split(out: str) -> list[str]:
    """Shared parser for split_message output: {"parts": [str, ...]} with at
    least one non-empty part. Strips a ``` fence. Raises BackendParseError."""
    import json

    raw = (out or "").strip().removeprefix("```json").removeprefix("```") \
        .removesuffix("```").strip()
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as e:
        raise BackendParseError(str(e)) from e
    parts = data.get("parts") if isinstance(data, dict) else None
    if not isinstance(parts, list) or not all(isinstance(p, str) for p in parts):
        raise BackendParseError(f"split is not {{parts: [str]}}: {out!r}")
    parts = [p.strip() for p in parts if p.strip()]
    if not parts:
        raise BackendParseError("split returned no parts")
    return parts


@runtime_checkable
class Backend(Protocol):
    def route(self, utterance: str, *, context: str | None = None) -> Intent: ...

    def extract(self, utterance: str, now: datetime, *, context: str | None = None) -> ExtractionResult: ...

    def split_message(self, text: str) -> list[str]:
        """Split a possibly-compound message into self-contained parts
        (prompts/split.txt, not voiced). Returns the parsed `parts` list of
        non-empty strings; raises BackendParseError on anything else. Only
        called when the orchestrator's deterministic gate
        (`_may_be_compound`) says the message could hold more than one
        request; the orchestrator also checks the parts invent nothing."""
        ...

    def plan(
        self, question: str, now: datetime, *, context: str | None = None
    ) -> dict:
        """Return the model's retrieval plan as a parsed JSON object (dict).
        Grounding/clamping happens in io_assistant.query.plan.ground_plan.
        Raise BackendParseError if the output is not a JSON object."""
        ...

    def phrase(
        self, question: str, rows: list[dict], shape: AnswerShape,
        *, context: str | None = None,
    ) -> str: ...

    def acknowledge(self, facts: str, *, context: str | None = None) -> str:
        """One natural sentence confirming what persist_store just wrote.
        `facts` is a plain-text list built from the written rows — the model
        only restates it, never adds or decides."""
        ...

    def summarize_chat(self, gist: str, turns: str) -> str:
        """Background polish (idle only): the previous one-paragraph gist of a
        chat plus the turns folded since -> an updated gist (<= ~300 chars)."""
        ...

    def explain(self, question: str, *, context: str | None = None) -> str:
        """How-to / general-knowledge answer in IO's voice. One call, no
        tools; the user runs any command themselves."""
        ...

    def summarize_file(self, title: str, head_text: str, *,
                       mime: str | None = None) -> dict:
        """One-time file summary for the index. Returns
        {"summary": str, "names": [str], "references": [str]}. Every part is
        deterministically validated before use (names → resolve_query_entities,
        references → path match). Raises BackendParseError on bad JSON."""
        ...

    def answer_from_files(self, question: str, files: list[dict], shape: str,
                          *, context: str | None = None) -> str:
        """Phrase an answer strictly from the supplied file material.
        `files` entries: {"path","title","summary","excerpts": [str]}."""
        ...

    def compose_mail(self, instruction: str, *, to_name: str,
                     reply_to: dict | None) -> dict:
        """Write an email's text in the user's voice. Returns {"subject","body"}
        (mail.model.parse_composed). Recipients, reply subject and sending are
        Python's (mail/turn.py); the result is only ever shown for approval or
        saved as a draft. Raises BackendParseError on bad JSON."""
        ...

    def summarize_mail(self, question: str, messages: list[dict]) -> str:
        """Answer/summarise strictly from the given emails
        ({"from","subject","date","body"})."""
        ...

    def propose_theme(self, request: str, planet: str, current: dict,
                      presets: list[str]) -> dict:
        """Galaxy map: a *proposed* theme patch for one planet as JSON. Python
        (galaxy.themes.clamp_patch) whitelists and clamps every value; the
        planet itself was already chosen in Python. Raises BackendParseError."""
        ...

    def agent_step(self, messages: list[dict], tools: list) -> "AgentTurn":
        """One round of the agent tool loop (io_assistant/agent/). `messages`
        is the neutral transcript (see agent/types.py); `tools` the ToolSpecs
        on offer (empty = must answer in text). Returns the model's text and
        any proposed tool calls — which Python validates, authorizes and runs.
        The model never executes anything itself."""
        ...
