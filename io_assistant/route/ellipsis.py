"""Elliptical follow-ups, rebuilt from the previous request without the model
(rules/llm-boundaries.md, deterministic first).

"Where's the tent?" / "and the ladder?"      -> "Where's the ladder?"
"How do I unzip a tar.gz?" / "what about a zip?" -> "How do I unzip a zip?"
"Remind me to call Dan Okafor on Friday" / "and Reyes on Monday"
                                              -> "Remind me to call Dan Reyes on Monday"
"What's on today?" / "and tomorrow?"          -> "What's on tomorrow?"

The follow-up names a replacement (an object, a person, a date, or both); it
takes the place of the same kind of thing in the previous request: a date for a
date, a known person for a person, otherwise the last noun phrase.
"""
from __future__ import annotations

import re

__all__ = ["expand"]

_LEAD = re.compile(
    r"^\W*(?:and|also|plus|ok(?:ay)?\s+and|what\s+about|how\s+about|and\s+what\s+about|and\s+how\s+about|"
    r"same\s+(?:for|with)|and\s+for|what\s+of)\s+(?P<x>.+?)\s*[?.!]*\s*$", re.I)
# the last determiner-led phrase of a request: "the tent", "a tar.gz", "my passport"
_NP = re.compile(r"\b(?:the|a|an|my|our|his|her|their|your)\s+[\w.'-]+(?:\s+[\w.'-]+){0,3}?(?=\s*[?.!]*\s*$)", re.I)
_NOT_NP = frozenset("i i'm you we they he she it it's then so is are was were went go going do did "
                    "love like think know want need have has had".split())
_TAIL_WORD = re.compile(r"[\w.'-]+(?=\s*[?.!]*\s*$)")


def _date_span(s: str):
    from io_assistant.resolve.dates import _clusters
    spans = _clusters(s)
    return spans[-1] if spans else None


def expand(text: str, prev: str | None, person_names: list[str] | None = None) -> str | None:
    """The previous request with the follow-up's replacement in place, or None."""
    m = _LEAD.match(text or "")
    if not m or not prev or len(m.group("x").split()) > 6:
        return None
    x = m.group("x").strip()
    from io_assistant.route.guards import _VERB_W
    words = re.findall(r"[a-z']+", x.lower())
    if not words or set(words) & _NOT_NP or words[0] in _VERB_W or words[0] == "me":
        return None                      # "and then I went home", "and remind me...": a request, not a stand-in
    p = prev.strip()
    if _LEAD.match(p):
        return None
    out = p
    # a date in the follow-up replaces the date in the previous request
    xd = _date_span(x)
    new_date = x[xd[0]: xd[1]] if xd else None
    obj = (x[: xd[0]] + x[xd[1]:]).strip(" ,") if xd else x
    obj = re.sub(r"\s+(?:on|at|for|by)$", "", obj, flags=re.I).strip()
    if new_date:
        pd = _date_span(out)
        if pd is not None:
            out = out[: pd[0]] + new_date + out[pd[1]:]
        elif not obj:
            return None
        else:
            out = re.sub(r"\s*([?.!]*)\s*$", lambda mm: f" {new_date}{mm.group(1)}", out, count=1)
    if obj:
        names = person_names or []
        who = _person(obj, names)
        old = next((n for n in sorted(names, key=len, reverse=True)
                    if re.search(rf"\b{re.escape(n)}\b", out, re.I)), None) if who else None
        if who and old:
            out = re.sub(rf"\b{re.escape(old)}\b", who, out, count=1, flags=re.I)
        else:
            pd = _date_span(out)
            head = out[: pd[0]].rstrip(" ,") if pd is not None else out
            tail = out[len(head):]
            np = list(_NP.finditer(head)) or list(_TAIL_WORD.finditer(head))
            if not np:
                return None
            a, b = np[-1].span()
            if not re.match(r"(?:the|a|an|my|our|his|her|their|your)\b", obj, re.I) and \
                    re.match(r"(?:the|a|an|my|our|his|her|their|your)\b", head[a:b], re.I):
                obj = head[a:b].split()[0] + " " + obj      # "and ladder?" keeps "the"
            out = head[:a] + obj + head[b:] + tail
    return out if out != p else None


def _person(obj: str, names: list[str]) -> str | None:
    """A known person the follow-up names: a full name, or a first/last name
    that only one person has."""
    o = obj.lower()
    full = [n for n in names if n.lower() == o]
    if full:
        return full[0]
    part = [n for n in names if o in n.lower().split()]
    return part[0] if len(part) == 1 else None
