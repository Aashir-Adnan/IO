"""The wake phrase, as text: what the confirm step accepts, and the stripping
of a leading "Hey IO" from a transcript. One table, so a variant is a one-line
change. Deterministic regex; no model.
"""
from __future__ import annotations

import re

__all__ = ["GREETINGS", "NAMES", "WAKE_RE", "confirms", "strip_wake"]

# what Whisper writes for the spoken phrase "Hey IO" (spellings it has produced)
GREETINGS = ("hey", "hay", "hi", "okay", "ok", "hello")
# The user says the letters: "hey eye oh". Whisper writes that "I.O.", "I O", "i-o",
# "eye oh", "IO" ... (regex pieces; the letters may be split by spaces, dots or dashes)
NAMES = (r"i[\s.\-]*o", r"eye[\s.\-]*(?:oh|o)", r"ay[\s.\-]*oh?", r"aio", r"eyo", r"iyo")

_g = "|".join(GREETINGS)
_n = "|".join(NAMES)
# the phrase, with punctuation between the words
WAKE_RE = re.compile(rf"\b(?:{_g})\b[\s,.!?\-]*(?:{_n})(?![a-z])[\s,.!?\-]*", re.I)
_TRAILING = re.compile(r"[\s,.!?\-]*$")


def confirms(transcript: str) -> bool:
    """True when the last ~2 s heard as text *end* with the wake phrase. Text
    after it means ordinary speech that merely sounded like it (Whisper also
    likes to echo its "Hey IO." prompt on speech), so it is rejected."""
    t = (transcript or "").strip()
    if not t:
        return False
    last = None
    for m in WAKE_RE.finditer(t):
        last = m
    if last is None:
        return False
    return _TRAILING.fullmatch(t[last.end():]) is not None


_LEAD = re.compile(rf"^\s*(?:{_g})\b[\s,.!?\-]*(?:{_n})(?![a-z])[\s,.!?\-:]*", re.I)


def strip_wake(text: str) -> str:
    """A transcript that still begins with "Hey IO," loses it ("" if that was all)."""
    return _LEAD.sub("", text or "", count=1).strip()
