"""Answering a numbered question ("which one?") by number, in text or by voice:
"2", "two", "the second one", "number three", "option 1", "last". Pure Python,
no model. Returns a 1-based index or None (the caller then tries the names)."""
from __future__ import annotations

import re

__all__ = ["pick_index", "is_cancel"]

_ORD = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3,
        "fourth": 4, "4th": 4, "fifth": 5, "5th": 5, "sixth": 6, "6th": 6}
_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
        "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7, "8": 8, "9": 9}
_HEARD = {"to": 2, "too": 2, "for": 4, "won": 1}      # how speech-to-text often writes them
_FILLER = {"the", "a", "number", "no", "option", "choice", "please", "folder", "it", "that",
           "go", "with", "pick", "choose", "open", "i", "want", "say", "lets", "let's", "take",
           "is", "its", "it's", "uh", "um", "and", "then", "yes", "yeah", "this"}
_CANCEL = re.compile(r"^\s*(?:never\s?mind|cancel|forget it|none|no thanks|stop|nope|neither)\b", re.I)


def is_cancel(reply: str) -> bool:
    return bool(_CANCEL.match(reply or ""))


def pick_index(reply: str, n: int) -> int | None:
    words = re.sub(r"[^\w\s']", " ", (reply or "").lower()).split()
    if not words or n < 1:
        return None
    for w in words:
        if w in _ORD and _ORD[w] <= n:
            return _ORD[w]
    if "last" in words:
        return n
    core = [w for w in words if w not in _FILLER]
    if len(core) == 1:
        v = _NUM.get(core[0]) or _HEARD.get(core[0])
        if v and v <= n:
            return v
    return None


_NAME_STOP = _FILLER | {"in", "on", "of", "inside", "under", "within", "one", "from", "my", "folder",
                        "directory", "called", "named", "at"}


def pick_by_name(reply: str, paths: list) -> int | None:
    """"the one in Work" / "the Documents one": the single candidate whose path
    mentions the most of the reply's words (1-based), None on a tie or no hit."""
    words = [w for w in re.sub(r"[^\w\s]", " ", (reply or "").lower()).split() if w not in _NAME_STOP]
    if not words:
        return None
    scores = []
    for p in paths:
        parts = {x.lower().rstrip("s") for part in getattr(p, "parts", ()) for x in re.split(r"[\s_\-.]+", part)}
        scores.append(sum(1 for w in words if w.rstrip("s") in parts))
    best = max(scores, default=0)
    if best == 0 or scores.count(best) != 1:
        return None
    return scores.index(best) + 1
