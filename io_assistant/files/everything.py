""""I need everything I have on <name>" — the shape that means "gather what's
known about this subject", which includes the user's files and their tags,
not only memory. Pure regex, no model."""
from __future__ import annotations

import re

__all__ = ["everything_subject"]

_LEAD = r"(?:(?:hey\s+)?io[,:]?\s+)?(?:(?:so|ok(?:ay)?|and)[,\s]+)?"
_ASK = (r"(?:(?:i\s+)?(?:need|want)|(?:can|could)\s+you\s+(?:get|give|show|find|pull\s+up)\s+me"
        r"|give\s+me|show\s+me|get\s+me|find\s+me|pull\s+up|bring\s+up|gather)\s+")
_ALL = (r"(?:everything|all|anything)(?:\s+(?:that\s+)?(?:i|you|we)\s+(?:have|got|know|hold|keep))?"
        r"(?:\s+(?:of\s+)?(?:my\s+)?(?:stuff|info|information|files?|documents?))?")
_WHAT = r"what(?:'s|\s+do|\s+have|\s+did)?\s+(?:i|you|we)\s+(?:have|got|hold|keep)"
_RE = re.compile(
    rf"^\s*{_LEAD}(?:{_ASK})?(?:{_ALL}|{_WHAT})\s+(?:on|about|regarding|for)\s+(?P<name>.+?)\s*[?.!]*\s*$",
    re.I)
# "…what do I have on Friday / on my plate / on today" is the calendar, not a subject
_NOT_SUBJECT = re.compile(
    r"^(?:my|the|this|next|last|today|tonight|tomorrow|yesterday|now|monday|tuesday"
    r"|wednesday|thursday|friday|saturday|sunday|\d)\b", re.I)


def everything_subject(text: str) -> str | None:
    m = _RE.match(text or "")
    if not m:
        return None
    name = m.group("name").strip()
    if not name or _NOT_SUBJECT.match(name) or len(name.split()) > 6:
        return None
    return name
