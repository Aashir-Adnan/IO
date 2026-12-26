"""Verb aliases for file commands — the one place to add a synonym.

Every alias below means the same action: register (index + tag) a folder or
file. "Organise" is only that: IO never moves, renames or deletes files, so
the reply must not promise more (`rearrange_requested` flags asks that do).

Deterministic table + regex, no model (rules/llm-boundaries.md).
"""
from __future__ import annotations

import re

__all__ = ["OPEN_ALIASES", "open_verb_re", "join_split_open", "REGISTER_ALIASES", "register_verb_re", "after_verb_re",
           "rearrange_requested", "ORGANISE_VERBS", "REARRANGE_WORDS", "verb_in"]

# alias -> needs a folder/directory word or a path in the sentence. Bare verbs
# that are ambiguous elsewhere ("add milk", "scan my passport") are guarded.
# ADD A SYNONYM HERE (one line); UK and US spellings both.
REGISTER_ALIASES: dict[str, bool] = {
    "remember": False, "index": False, "register": False, "watch": False,
    "keep track of": False,
    "organise": False, "organize": False,
    "catalogue": True, "catalog": True, "scan": True, "add": True,
}
# Spoken or typed ways to ask IO to open a folder in its own file explorer.
# ADD A SYNONYM HERE (one line). Matched case-insensitively, longest first.
OPEN_ALIASES: tuple[str, ...] = (
    "open", "open up", "pull up", "pull off", "show me", "show", "bring up", "go to",
    "take me to", "browse", "launch", "display", "let me see",
)
# "pull my work folder up" -> "pull up my work folder" ("pull off" is a common STT slip)
_SPLIT_UP = re.compile(r"\b(pull|bring)\s+((?:the|my|that|this)\s+[\w' -]*?\b(?:folders?|director(?:y|ies)))\s+up\b", re.I)


def join_split_open(text: str) -> str:
    return _SPLIT_UP.sub(lambda m_: f"{m_.group(1)} up {m_.group(2)}", text)

# the aliases whose reply carries the "I index and tag, never move" note
ORGANISE_VERBS = {"organise", "organize"}

_FOLDER_WORD = re.compile(r"\b(folders?|director(?:y|ies))\b", re.I)


def _alt(names) -> str:
    return "|".join(sorted((re.escape(n) for n in names), key=len, reverse=True))


def open_verb_re() -> re.Pattern:
    return re.compile(rf"\b({_alt(OPEN_ALIASES)})\b\s+(.*)", re.I)


def register_verb_re() -> re.Pattern:
    return re.compile(rf"\b({_alt(REGISTER_ALIASES)})\b", re.I)


def after_verb_re() -> re.Pattern:
    return re.compile(rf"\b(?:{_alt(REGISTER_ALIASES)})\b\s+(.*)", re.I)


def verb_in(text: str, has_path: bool) -> str | None:
    """The lower-cased alias that makes ``text`` a register command, or None.
    Guarded aliases only count with a folder word or a path."""
    ok_guard = has_path or bool(_FOLDER_WORD.search(text))
    for m_ in register_verb_re().finditer(text):
        v = m_.group(1).lower()
        if not REGISTER_ALIASES[v] or ok_guard:
            return v
    return None


REARRANGE_WORDS = (r"(?:rename|renaming|move|moving|sort|sorting|rearrange|reorgani[sz]e"
                   r"|tidy|clean\s*up|delete|group)\b")
_REARRANGE = re.compile(r"\b" + REARRANGE_WORDS, re.I)


def rearrange_requested(text: str) -> bool:
    """True when the user also asked to change the files themselves."""
    return bool(_REARRANGE.search(text or ""))
