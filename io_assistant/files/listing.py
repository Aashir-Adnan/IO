"""'What's in my Downloads folder?' answered by Python — no model call.

Deterministic first (rules/llm-boundaries.md): a folder listing used to cost a
route call, a file-index miss and a multi-step agent run (~8 s on the local
4B). Here a regex recognises the ask, the folder is resolved
(path → allowed root by name → `resolve_folder`), and the entries are listed
through the agent's own `FsTools` reach rules (AccessGate, hard-denied dirs,
excluded/symlinked entries hidden). Anything not recognised or not resolved
returns None and the turn goes on to the normal pipeline.
"""
from __future__ import annotations

import re
from pathlib import Path

__all__ = ["listing_folder_phrase", "list_folder_reply"]

_FOLDER = r"(?:my\s+|the\s+)?(?P<f>[~/\w.\- ]{1,60}?)(?:\s+(?:folder|directory|dir))?"
_END = r"\s*[?.!]*\s*$"
_ASKS = [
    re.compile(r"^\s*(?:what'?s|whats|what\s+is|what\s+files\s+are|what'?s\s+all"
               r"|show\s+me\s+what'?s|tell\s+me\s+what'?s)\s+(?:in|inside|under)\s+"
               + _FOLDER + _END, re.I),
    re.compile(r"^\s*(?:list|show(?:\s+me)?)\s+(?:all\s+)?(?:the\s+)?"
               r"(?:files|contents|stuff)\s+(?:in|inside|of|under)\s+" + _FOLDER + _END, re.I),
    re.compile(r"^\s*list\s+(?:my\s+|the\s+)?(?P<f>[~/\w.\- ]{1,60}?)\s+(?:folder|directory|dir)"
               + _END, re.I),
]
# words that mean the ask is about something other than a folder's contents
_NOT_FOLDER = re.compile(r"\b(news|calendar|schedule|list|plan|plate|diary|agenda|"
                         r"inbox|email|cart|about)\b", re.I)
_SHOW_CAP = 40


def listing_folder_phrase(text: str) -> str | None:
    """The folder phrase when ``text`` asks for a folder's contents."""
    for pat in _ASKS:
        mt = pat.match(text or "")
        if mt:
            f = mt.group("f").strip()
            if f and len(f.split()) <= 4 and not _NOT_FOLDER.search(f):
                return f
    return None


def _size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} {unit}" if unit == "bytes" else f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.0f} GB"


def _resolve(phrase: str, tools, session, gate, files_cfg) -> Path | None:
    from io_assistant.agent.fs import ToolError
    from io_assistant.files.command import resolve_folder

    if "/" in phrase or phrase.startswith("~"):
        try:
            p = tools.resolve(phrase)
        except ToolError:
            return None
        return p if p.is_dir() else None
    for root in gate.roots:
        if root.name.lower() == phrase.lower():
            return root
    res = resolve_folder(phrase, session, gate, files_cfg)
    return res.path if res.kind == "one" else None


def list_folder_reply(phrase: str, *, tools, session, gate, files_cfg) -> str | None:
    """A templated listing of the folder ``phrase`` names, or None when it
    can't be resolved / reached (the caller falls through)."""
    from io_assistant.agent.fs import ToolError

    folder = _resolve(phrase, tools, session, gate, files_cfg)
    if folder is None:
        return None
    try:
        folder = tools.resolve(str(folder))      # reach check (hard-deny + gate)
        entries = sorted((e for e in folder.iterdir() if tools._visible(e)),
                         key=lambda e: (not e.is_dir(), e.name.lower()))
    except (ToolError, OSError):
        return None
    dirs = [e for e in entries if e.is_dir()]
    files = [e for e in entries if not e.is_dir()]
    if not entries:
        return f"Your {folder.name} folder is empty."

    def n(k, word):
        return f"{k} {word}{'' if k == 1 else 's'}"

    parts = [p for p in (dirs and n(len(dirs), "folder"), files and n(len(files), "file")) if p]
    lines = [f"Your {folder.name} folder has {' and '.join(parts)}:"]
    for e in entries[:_SHOW_CAP]:
        if e.is_dir():
            lines.append(f"- {e.name}/")
        else:
            try:
                lines.append(f"- {e.name} ({_size(e.stat().st_size)})")
            except OSError:
                lines.append(f"- {e.name}")
    if len(entries) > _SHOW_CAP:
        lines.append(f"…and {len(entries) - _SHOW_CAP} more.")
    return "\n".join(lines)
