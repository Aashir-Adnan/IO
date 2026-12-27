"""Time-zone answers in Python (zoneinfo), never the model (rules/llm-boundaries.md).

Grammar: a clock question names zones (cities, countries, abbreviations, "here")
and optionally a time; the answer is a template.
  - "what time is it in Tokyo (right now)?"                       -> now there
  - "...in Tokyo if it's 10 here in London?" / "convert 3pm EST to PST" /
    "what is midnight in Dubai in London time?" / "3pm London time in New York"
                                                                 -> that time converted
  - "time difference between New York and LA" / "how far ahead is Tokyo?"
                                                                 -> hours apart
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from io_assistant.resolve.zones import zone_for

__all__ = ["tz_answer"]

_Q = r"^\W*(?:(?:hey\s+)?io[,:\s]+)?(?:(?:so|and|ok(?:ay)?|please)[\s,]+)*(?:(?:can|could)\s+you\s+(?:tell\s+me\s+)?)?"
_TIME = (r"(?P<t>\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)?|noon|midday|midnight)")
_PLACE = r"(?:the\s+)?[a-z][a-z .'-]{1,30}?"

_NOW = re.compile(_Q + r"(?:what(?:'s|\s+is)\s+the\s+time|what\s+time\s+is\s+it|(?:the\s+)?(?:current\s+|local\s+)?time)"
                  rf"\s+(?:right\s+now\s+|now\s+)?in\s+(?P<to>{_PLACE})(?:\s+(?:right\s+)?now)?"
                  rf"(?:[\s,]+(?:if|when)\s+it(?:'s|\s+is)\s+{_TIME}(?:\s+(?:here|there))?(?:\s+in\s+(?P<frm>{_PLACE}))?)?"
                  r"\s*\??\s*$", re.I)
_CONVERT = re.compile(
    _Q + r"(?:convert\s+|what(?:'s|\s+is)\s+|what\s+time\s+is\s+|when\s+is\s+)?" + _TIME
    + rf"(?:\s+(?:in\s+)?(?P<frm>{_PLACE}))?(?:\s+time)?\s+(?:to|in|into|for)\s+(?P<to>{_PLACE})(?:\s+time)?\s*\??\s*$", re.I)
_DIFF = re.compile(
    _Q + r"(?:what(?:'s|\s+is)\s+the\s+)?time\s+difference\s+(?:between\s+)?(?P<a>" + _PLACE + r")\s+(?:and|vs|to)\s+(?P<b>"
    + _PLACE + r")\s*\??\s*$"
    r"|" + _Q + r"how\s+(?:many\s+hours|far)\s+(?:ahead|behind)\s+(?:of\s+(?:me|us|here)\s+)?is\s+(?P<c>" + _PLACE
    + r")(?:\s+(?:of|from|than)\s+(?P<d>" + _PLACE + r"))?\s*\??\s*$", re.I)


_HERE = re.compile(_Q + r"(?:what(?:'s|\s+is)\s+the\s+time|what\s+time\s+is\s+it|(?:the\s+)?(?:current\s+|local\s+)?time)"
                   r"(?:\s+(?:right\s+)?now|\s+here)?\s*\??\s*$", re.I)


def _zone(name: str | None, here):
    if name is None:
        return here
    n = re.sub(r"\s+(?:time|now|right now)$", "", name.strip().lower())
    if n in ("here", "me", "us", "my time", "local", "local time", "my place"):
        return here
    return zone_for(n)


def _clock(d: datetime) -> str:
    return d.strftime("%-I:%M %p").replace(":00 ", " ").lower()


def _label(name: str | None, z) -> str:
    if name is None or name.strip().lower() in ("here", "me", "us", "local", "local time"):
        return "your time"
    n = name.strip()
    return n.upper() if len(n) <= 4 else n.title()


def _parse_time(t: str) -> tuple[int, int] | None:
    t = t.lower().replace(".", "").replace(" ", "")
    if t in ("noon", "midday"):
        return 12, 0
    if t == "midnight":
        return 0, 0
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?(am|pm)?", t)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3):
        if h > 12:
            return None
        h = h % 12 + (12 if m.group(3) == "pm" else 0)
    return (h, mi) if h < 24 and mi < 60 else None


def _day_note(src: datetime, out: datetime) -> str:
    d = (out.date() - src.date()).days
    return "" if d == 0 else (" the next day" if d == 1 else " the day before" if d == -1 else "")


def tz_answer(text: str, now: datetime) -> str | None:
    t = (text or "").strip()
    if not t or not re.search(r"time|\d|noon|midnight|midday|ahead|behind", t, re.I):
        return None
    here = now.tzinfo
    if _HERE.match(t):                 # "what time is it?" - the user's own clock
        return f"It's {_clock(now)}."

    m = _DIFF.match(t)
    if m:
        a, b = (m.group("a"), m.group("b")) if m.group("a") else (m.group("c"), m.group("d"))
        za, zb = _zone(a, here), _zone(b, here)
        if za is None or zb is None:
            return None
        oa, ob = now.astimezone(za).utcoffset(), now.astimezone(zb).utcoffset()
        h = (oa - ob).total_seconds() / 3600
        if h == 0:
            return f"{_label(a, za)} and {_label(b, zb)} are on the same time right now."
        hrs = f"{abs(h):g} hour{'s' if abs(h) != 1 else ''}"
        return f"{_label(a, za)} is {hrs} {'ahead of' if h > 0 else 'behind'} {_label(b, zb)} right now."

    m = _NOW.match(t)
    if m:
        zt = _zone(m.group("to"), None)
        if zt is None:
            return None
        if m.group("t"):
            hm = _parse_time(m.group("t"))
            zf = _zone(m.group("frm"), here)
            if hm is None or zf is None:
                return None
            h, mi = hm
            src = now.astimezone(zf).replace(hour=h, minute=mi, second=0, microsecond=0)
            out = src.astimezone(zt)
            return (f"If it's {_clock(src)} in {_label(m.group('frm'), zf)}, it's {_clock(out)}"
                    f"{_day_note(src, out)} in {_label(m.group('to'), zt)}.")
        there = now.astimezone(zt)
        return f"It's {_clock(there)} on {there.strftime('%A')} in {_label(m.group('to'), zt)}."

    m = _CONVERT.match(t)
    if m and (m.group("frm") or re.search(r"\b(?:convert|time)\b", t, re.I)):
        zt = _zone(m.group("to"), None)
        zf = _zone(m.group("frm"), here) if m.group("frm") else here
        hm = _parse_time(m.group("t"))
        if zt is None or zf is None or hm is None:
            return None
        src = now.astimezone(zf).replace(hour=hm[0], minute=hm[1], second=0, microsecond=0)
        out = src.astimezone(zt)
        frm = _label(m.group("frm"), zf)
        return f"{_clock(src)} {frm} is {_clock(out)}{_day_note(src, out)} {_label(m.group('to'), zt)}."
    return None
