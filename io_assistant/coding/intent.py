"""Recognise a coding handoff ("I want <work> done on <project>") and its
follow-ups ("merge it", "cancel it"). Pure regex: no model call decides that a
message is a handoff or which project it names.

A match is `strong` when the message says Claude, or calls the target a
repo / project / codebase. A weak match ("I want X done on Y", "On Y, do X")
only counts when Y turns out to be one of the user's git repos — the
orchestrator falls through otherwise, so "the dishes done on Monday" is never
hijacked.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["Handoff", "parse_handoff", "parse_followup"]

_NAME = r"(?P<project>[\w][\w.\-]*)"
_KIND = r"(?:project|repo|repository|codebase|code\s*base)"
_OWNER = r"(?:my\s+|the\s+|our\s+)?"
_CLAUDE = r"claude(?:\s+code)?"


@dataclass(frozen=True)
class Handoff:
    work: str
    project: str
    strong: bool


_SHAPES: list[tuple[re.Pattern, bool | None]] = [
    # have / ask / get claude (code) (to) <work> on|in|to <project>
    (re.compile(rf"^(?:please\s+)?(?:have|ask|get|use|tell|let)\s+{_CLAUDE}\s+(?:to\s+)?"
                rf"(?P<work>.+?)\s+(?:on|in|to|for)\s+{_OWNER}{_NAME}(?:\s+{_KIND})?$", re.I),
     True),
    # I want <work> done on|in <project>
    (re.compile(rf"^(?:i\s+want|i'd\s+like|i\s+would\s+like|i\s+need)\s+(?P<work>.+?)\s+done\s+"
                rf"(?:on|in|for)\s+{_OWNER}{_NAME}(?P<kind>\s+{_KIND})?$", re.I),
     None),
    # On|In <project> (repo)[,:] <work>
    (re.compile(rf"^(?:on|in)\s+{_OWNER}{_NAME}(?P<kind>\s+{_KIND})?\s*[,:]\s*(?P<work>.+)$",
                re.I),
     None),
    # <work> on|in my|the <project> repo|project|codebase
    (re.compile(rf"^(?P<work>.+?)\s+(?:on|in)\s+(?:my|the|our)\s+{_NAME}\s+{_KIND}$", re.I),
     True),
]


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).rstrip(" .!?")


def parse_handoff(text: str) -> Handoff | None:
    t = _clean(text)
    if not t:
        return None
    for rx, strong in _SHAPES:
        mt = rx.match(t)
        if not mt:
            continue
        work = mt.group("work").strip(" ,:")
        if len(work.split()) < 2:          # "I want that done on X" — no work named
            return None
        if strong is None:
            strong = bool(mt.groupdict().get("kind"))
        return Handoff(work=work, project=mt.group("project"), strong=strong)
    return None


_JOB = rf"(?:the\s+)?(?:coding(?:\s+job|\s+task)?|handoff|{_CLAUDE}(?:\s+(?:job|task|run))?)"
_MERGE = re.compile(
    rf"^merge\s+(?:it|that|this|the\s+(?:branch|changes|work|fix)|{_CLAUDE}'?s?\s+"
    rf"(?:work|changes))(?:\s+(?:in|please|now))*$", re.I)
_CANCEL = re.compile(
    rf"^(?:cancel|stop|abort|kill)\s+(?:it|that|{_JOB})(?:\s+(?:please|now))*$", re.I)
_STATUS = re.compile(
    rf"^(?:how'?s|how\s+is|is)\s+{_JOB}\s+(?:going|doing|done|finished|coming\s+along)"
    rf"|^{_JOB}\s+(?:status|progress)$", re.I)


def parse_followup(text: str) -> str | None:
    """"merge" | "cancel" | "status" | None. Only meaningful while a handoff
    exists — the orchestrator checks that before acting."""
    t = _clean(text)
    if _MERGE.match(t):
        return "merge"
    if _CANCEL.match(t):
        return "cancel"
    if _STATUS.match(t):
        return "status"
    return None
