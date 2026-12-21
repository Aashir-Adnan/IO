"""Deterministic STORE routing for plain fact statements the model router
misfiles (rules/llm-boundaries.md, deterministic first).

"My passport is in the top drawer" was routed to FILE (then the agent) and
"Maya's birthday is March 3rd" to UNKNOWN, so neither was saved. Two narrow
statement shapes skip the router and go straight to extraction:

- location: a possessive/definite subject + is/are + a place preposition
  ("my keys are on the hook", "the wifi password is in my notebook");
- date: a possessive subject + is/are/falls + a date
  ("Maya's birthday is March 3rd", "my dentist appointment is on Tuesday").

Questions, and anything that names a folder/path (a FILE request), never match.
"""
from __future__ import annotations

import re

__all__ = ["is_store_statement"]

_POSSESSOR = r"(?:my|our|the|[A-Z][\w'-]*'s|my\s+\w+'s|our\s+\w+'s)"
_SUBJECT = rf"^\s*{_POSSESSOR}\s+(?:[\w'-]+\s+){{0,3}}?(?:is|are|'s)\s+(?:still\s+|now\s+|usually\s+|always\s+)?"

_LOCATION = re.compile(
    _SUBJECT
    + r"(?:parked\s+|kept\s+|stored\s+|left\s+|hidden\s+)?"
    + r"(?:in|on|at|under|inside|behind|beside|by|above|below|next\s+to|"
    + r"on\s+top\s+of|underneath|with)\s+\S",
    re.I,
)

_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|"
          r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_DATE = (rf"(?:{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?\b"
         rf"|(?:the\s+)?\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}\b"
         rf"|{_WEEKDAY}\b|tomorrow\b|today\b|tonight\b"
         rf"|next\s+(?:week|month|year|{_WEEKDAY})\b"
         rf"|\d{{1,2}}[/.-]\d{{1,2}}(?:[/.-]\d{{2,4}})?\b)")
_DATE_STATEMENT = re.compile(
    rf"^\s*(?:my|our|the|[A-Z][\w'-]*'s|my\s+\w+'s|our\s+\w+'s)\s+(?:[\w'-]+\s+){{0,3}}?"
    rf"(?:is|are|'s|falls)\s+(?:on\s+|in\s+|this\s+)?{_DATE}",
    re.I,
)

_QUESTION = re.compile(
    r"\?\s*$|^\s*(?:where|when|what|which|who|whose|why|how|is|are|do|does|did|"
    r"can|could|will|would|should|have|has)\b",
    re.I,
)
# a folder/path means the user is talking about files: leave it to the router
_FILESY = re.compile(
    r"\b(?:folder|directory|dir|drive|documents|downloads|desktop|file|files)\b"
    r"|[~/\\]|\b[a-z]:\\",
    re.I,
)


def is_store_statement(text: str) -> bool:
    t = (text or "").strip()
    if not t or len(t.split()) > 20:
        return False
    if _QUESTION.search(t) or _FILESY.search(t):
        return False
    return bool(_LOCATION.search(t) or _DATE_STATEMENT.search(t))
