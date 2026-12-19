"""Deterministic parsers for the ChatGPT, Claude and Gemini data exports.

The service is detected from the data's *shape*, never the file name, and
each parser yields normalized conversations of the user's own turns with
timestamps. Assistant / system / tool turns are dropped here. Formats are
documented in docs/importing-ai-exports.md."""
from __future__ import annotations

import html
import json
import re
import zlib
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal

from io_assistant.importer.safezip import ExportTooLarge, read_members

__all__ = [
    "Conversation", "Export", "ImportFormatError", "Service", "Turn",
    "detect", "load_export", "parse_text",
]

Service = Literal["chatgpt", "claude", "gemini", "paste"]


class ImportFormatError(Exception):
    """Not an export IO recognises, or a broken one."""


@dataclass
class Turn:
    text: str
    at: datetime | None
    has_attachment: bool = False


@dataclass
class Conversation:
    id: str
    title: str
    turns: list[Turn] = field(default_factory=list)


@dataclass
class Export:
    service: Service
    conversations: list[Conversation]
    total_messages: int = 0      # every message seen, any author
    user_messages: int = 0       # the user's own


# --- detection -----------------------------------------------------------------

def _first_dict(data) -> dict | None:
    if not isinstance(data, list):
        return None
    for x in data[:20]:
        if isinstance(x, dict):
            return x
    return None


def detect(data) -> Service | None:
    """Which service produced this parsed JSON, from its shape alone."""
    d = _first_dict(data)
    if d is None:
        return None
    if isinstance(d.get("mapping"), dict):
        return "chatgpt"
    if isinstance(d.get("chat_messages"), list):
        return "claude"
    if isinstance(d.get("title"), str) and "time" in d and ("header" in d or "products" in d):
        return "gemini"
    return None


# --- timestamps ----------------------------------------------------------------

def _epoch(v) -> datetime | None:
    if isinstance(v, (int, float)) and v > 0:
        try:
            return datetime.fromtimestamp(float(v), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    return None


def _iso(v) -> datetime | None:
    if not isinstance(v, str) or not v:
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# --- ChatGPT -------------------------------------------------------------------

_CG_TEXT_TYPES = {"text", "multimodal_text"}


def _cg_active_path(conv: dict) -> list[dict]:
    """Messages on the branch the user last saw: current_node -> root."""
    mapping = conv.get("mapping") or {}
    node_id = conv.get("current_node")
    if node_id not in mapping:              # fall back to the deepest leaf
        leaves = [k for k, v in mapping.items() if isinstance(v, dict) and not v.get("children")]
        node_id = leaves[-1] if leaves else None
    path: list[dict] = []
    seen: set = set()
    while node_id is not None and node_id in mapping and node_id not in seen:
        seen.add(node_id)
        node = mapping[node_id] if isinstance(mapping[node_id], dict) else {}
        if isinstance(node.get("message"), dict):
            path.append(node["message"])
        node_id = node.get("parent")
    path.reverse()
    return path


def _parse_chatgpt(data: list) -> Export:
    convs: list[Conversation] = []
    total = user = 0
    for c in data:
        if not isinstance(c, dict):
            continue
        conv = Conversation(str(c.get("id") or c.get("conversation_id") or len(convs)),
                            str(c.get("title") or ""))
        default_at = _epoch(c.get("create_time"))
        for msg in _cg_active_path(c):
            role = ((msg.get("author") or {}).get("role"))
            content = msg.get("content") or {}
            ctype = content.get("content_type")
            if role in ("user", "assistant", "tool") and ctype != "user_editable_context":
                total += 1
            if role != "user":
                continue
            at = _epoch(msg.get("create_time")) or default_at
            if ctype == "user_editable_context":       # custom instructions
                profile = content.get("user_profile")
                if isinstance(profile, str) and profile.strip():
                    conv.turns.append(Turn(profile.strip(), at))
                continue
            if ctype not in _CG_TEXT_TYPES:
                continue
            parts = content.get("parts") or []
            text = "\n".join(p for p in parts if isinstance(p, str)).strip()
            has_att = any(isinstance(p, dict) for p in parts) or bool(
                (msg.get("metadata") or {}).get("attachments"))
            user += 1
            if text:
                conv.turns.append(Turn(text, at, has_attachment=has_att))
        convs.append(conv)
    return Export("chatgpt", convs, total, user)


# --- Claude --------------------------------------------------------------------

def _parse_claude(data: list) -> Export:
    convs: list[Conversation] = []
    total = user = 0
    for c in data:
        if not isinstance(c, dict):
            continue
        conv = Conversation(str(c.get("uuid") or len(convs)), str(c.get("name") or ""))
        for msg in c.get("chat_messages") or []:
            if not isinstance(msg, dict):
                continue
            total += 1
            if msg.get("sender") != "human":
                continue
            user += 1
            text = msg.get("text") if isinstance(msg.get("text"), str) else ""
            if not text.strip():
                text = "\n".join(
                    b.get("text", "") for b in (msg.get("content") or [])
                    if isinstance(b, dict) and b.get("type") == "text"
                    and isinstance(b.get("text"), str))
            text = text.strip()
            if text:
                conv.turns.append(Turn(
                    text, _iso(msg.get("created_at")) or _iso(c.get("created_at")),
                    has_attachment=bool(msg.get("attachments") or msg.get("files"))))
        convs.append(conv)
    return Export("claude", convs, total, user)


# --- Gemini --------------------------------------------------------------------

# The prompt label is localized; these are the ones we know. An entry whose
# title carries none of them is an action ("Used…", "Gave feedback…"), not a
# prompt, and is dropped.
_GEMINI_PROMPT = re.compile(
    r"^(?:Prompted|Asked|Eingegebener Prompt:|Prompt eingegeben:|Has preguntado:|"
    r"Petición:|Requête :|A demandé :|Prompt inserito:|Prompt enviado:|"
    r"Gevraagd:|Prompt ingevoerd:)\s*",
    re.IGNORECASE,
)


def _gemini_prompt(title: str) -> str | None:
    m = _GEMINI_PROMPT.match(title.replace(" ", " "))
    if not m:
        return None
    return title.replace(" ", " ")[m.end():].strip() or None


def _parse_gemini_items(items: list[tuple[str, datetime | None]], total: int) -> Export:
    conv = Conversation("gemini", "Gemini Apps")
    for title, at in items:
        prompt = _gemini_prompt(title)
        if prompt:
            conv.turns.append(Turn(prompt, at))
    n = len(conv.turns)
    return Export("gemini", [conv], total, n)


def _parse_gemini_json(data: list) -> Export:
    items = [(d["title"], _iso(d.get("time")))
             for d in data if isinstance(d, dict) and isinstance(d.get("title"), str)]
    return _parse_gemini_items(items, len(items))


class _ActivityHTML(HTMLParser):
    """Collects the text of every left-hand `content-cell` in My Activity HTML."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cells: list[list[str]] = []
        self._depth = 0          # div depth inside the current content cell
        self._buf: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag != "div":
            if tag == "br" and self._buf is not None:
                self._buf.append("\n")
            return
        if self._buf is not None:
            self._depth += 1
            return
        cls = dict(attrs).get("class") or ""
        if "content-cell" in cls and "text-right" not in cls:
            self._buf, self._depth = [], 0

    def handle_endtag(self, tag):
        if tag != "div" or self._buf is None:
            return
        if self._depth:
            self._depth -= 1
            return
        self.cells.append("".join(self._buf).split("\n"))
        self._buf = None

    def handle_data(self, data):
        if self._buf is not None:
            self._buf.append(data)


def _parse_html_time(s: str) -> datetime | None:
    from dateutil import parser as dp

    s = s.replace(" ", " ").replace(" ", " ").strip()
    s = re.sub(r"\s[A-Z]{2,5}$", "", s)        # "PKT" etc: dateutil can't map these
    try:
        d = dp.parse(s, fuzzy=False)
    except (ValueError, OverflowError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _parse_gemini_html(text: str) -> Export | None:
    p = _ActivityHTML()
    p.feed(text)
    items: list[tuple[str, datetime | None]] = []
    for lines in p.cells:
        lines = [ln.strip() for ln in lines if ln.strip()]
        if len(lines) < 2:
            continue
        at = _parse_html_time(lines[-1])
        items.append((html.unescape(" ".join(lines[:-1])), at))
    if not items:
        return None
    return _parse_gemini_items(items, len(items))


# --- entry point ----------------------------------------------------------------

_PARSERS = {"chatgpt": _parse_chatgpt, "claude": _parse_claude, "gemini": _parse_gemini_json}


def load_export(path: str | Path) -> Export:
    """Parse an export (zip or inner file). Raises ImportFormatError when no
    part of it is a recognised export, ExportTooLarge past the size caps."""
    found: Export | None = None
    try:
        members = list(read_members(path))
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError) as e:
        raise ImportFormatError(f"couldn't read the file: {e}") from e
    except ExportTooLarge:
        raise
    for name, raw in members:
        part: Export | None = None
        if name.lower().endswith(".html"):
            part = _parse_gemini_html(raw.decode("utf-8", "replace"))
        else:
            try:
                data = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                continue
            service = detect(data)
            if service is None:
                continue
            part = _PARSERS[service](data)
        if part is None:
            continue
        if found is None:
            found = part
        elif found.service == part.service:      # split ChatGPT parts
            found.conversations += part.conversations
            found.total_messages += part.total_messages
            found.user_messages += part.user_messages
        # a different service inside the same zip is ignored: first one wins
    if found is None:
        raise ImportFormatError(
            "this doesn't look like a ChatGPT, Claude or Gemini export")
    return found


# --- pasted text (approach A: an AI's own summary of what it knows) -------------

_FENCE_BLOCK = re.compile(r"(?:```|~~~)[^\n]*\n(.*?)(?:```|~~~|$)", re.DOTALL)
_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d{1,3}[.)])\s+")


def parse_text(text: str, *, at: datetime | None = None) -> Export:
    """Text an assistant wrote about the user, pasted in. Every line is a
    statement about the user, so each is a turn. The prompt asks for the list
    inside a code block, so when there is one only its contents are read (the
    chatter around it is not). Markdown headings and blank lines are dropped;
    bullets and numbering are stripped."""
    at = at or datetime.now(timezone.utc)
    text = text or ""
    blocks = _FENCE_BLOCK.findall(text)
    if blocks:
        text = "\n".join(blocks)
    convs: list[Conversation] = []
    conv = Conversation("paste-0", "")
    for raw in text.splitlines():
        line = _BULLET.sub("", raw).strip()
        if not line:
            continue
        if line.startswith("#") or (line.endswith(":") and len(line) < 60):
            # a heading starts a section; its title sets the facts' domain
            if conv.turns:
                convs.append(conv)
            conv = Conversation(f"paste-{len(convs) + 1}", line.lstrip("#").rstrip(":").strip())
            continue
        conv.turns.append(Turn(line, at))
    if conv.turns:
        convs.append(conv)
    n = sum(len(c.turns) for c in convs)
    return Export("paste", convs or [Conversation("paste-0", "")], n, n)
