"""Warm closers after a normal reply — no model call (rules/llm-boundaries.md).

A short, content-aware line ("Enjoy it, Aashir!") is appended to replies that
confirm something saved or finished. Keyword table -> category -> a rotation of
phrasings keyed on a counter, so tests can pin it. Never on questions, errors,
refusals or gates; sad/serious content gets a gentle line or nothing.
"""
from __future__ import annotations

import os
import re

__all__ = ["Warmth", "CLOSERS", "GENTLE", "eligible", "owner_first_name"]

CLOSERS: dict[str, list[str]] = {
    "meal": ["Enjoy it!", "Have a great time!", "Enjoy yourself!"],
    "appointment": ["Good luck!", "Hope it goes well!", "All the best!"],
    "travel": ["Safe travels!", "Have a great trip!", "Travel safe!"],
    "birthday": ["Hope it's a great one!", "Hope it's a lovely day!"],
    "done": ["Nice work!", "Well done!", "One less thing!"],
    "reminder": ["I've got you.", "I'll keep track.", "Leave it with me."],
    "shopping": ["Added, happy shopping!", "On the list, happy shopping!"],
    "fallback": ["Got it.", "Noted.", "All set.", "Done."],
}
GENTLE = ["I'm here.", "Take care."]

_R = lambda p: re.compile(p, re.I)  # noqa: E731
_EMERGENCY = _R(r"\b(emergency|ambulance|suicid\w*|kill myself|overdose|can'?t breathe|heart attack)\b")
_SENSITIVE = _R(r"\b(died|dies|death|dead|passed away|funeral|hospital|cancer|sick|ill|illness|surgery|"
                r"chemo\w*|diagnos\w*|grief|grieving|bad news|stressed|anxious|overwhelmed|depressed|"
                r"sad|miscarriage|burial|condolences)\b|lost my")
_NEGATED = _R(r"\b(cancel\w*|called off|postpone\w*|no longer|not going|skip\w*|won'?t be|can'?t make|resched\w*)\b")
_BAD_REPLY = _R(r"\b(can'?t|cannot|couldn'?t|could not|unable|sorry|don'?t see|no such|failed|error|"
                r"won'?t|wrong|not allowed|refuse|never mind)\b")
_CATS: list[tuple[str, re.Pattern]] = [
    ("birthday", _R(r"\b(birthday|anniversary|bday)\b")),
    ("travel", _R(r"\b(flight|trip|travel\w*|vacation|holiday|train to|road trip|fly(?:ing)? to)\b")),
    ("appointment", _R(r"\b(dentist|doctor|exam|interview|appointment|check-?up|test|viva)\b")),
    ("meal", _R(r"\b(dinner|lunch|breakfast|brunch|party|coffee with|drinks|movie|picnic|bbq|barbecue|wedding)\b")),
    ("reminder", _R(r"\b(remind\w*|reminder|task|to-?do|don'?t forget|need to|have to)\b")),
]
_SHOP = _R(r"^added .* to your .*list|\b(?:to|on) your (?!to-do).*\blist\b|\b(shopping|grocery) list\b")
_OPENERS = ("Okay, ", "Got it, ", "Sure, ", "Sounds good, ")
_DONE_MSG = ("Marked done",)


def eligible(result) -> bool:
    """Only replies that confirm a save or a finished task; never gates/asks/errors."""
    if result.intent_kind != "ack" or result.pending is not None or result.ask is not None:
        return False
    return result.stored is not None or result.message.startswith(_DONE_MSG)


def owner_first_name(config) -> str:
    """ui.name, else the OS user when it looks like a real first name; never hard-coded."""
    n = (config.ui.name or os.environ.get("USER") or os.environ.get("USERNAME") or "").strip()
    return n[:1].upper() + n[1:] if n.isalpha() and n.lower() not in {"root", "user", "admin"} else ""


class Warmth:
    """Per-orchestrator (one local user) counter; ``start`` pins the rotation in tests."""

    def __init__(self, name_fn=lambda: "", start: int = 0):
        self._name, self.n, self._last = name_fn, start, ""

    def category(self, text: str, message: str) -> str:
        if message.startswith(_DONE_MSG):
            return "done"
        if _NEGATED.search(text):
            return "fallback"
        if _SHOP.search(message) or _SHOP.search(text):
            return "shopping"
        return next((c for c, p in _CATS if p.search(text)), "fallback")

    def warm(self, text: str, message: str) -> str:
        if "remind you" in message:          # "Okay, I'll remind you to …" is already the warm line
            return message
        if message.rstrip().endswith("?") or _BAD_REPLY.search(message) or _EMERGENCY.search(text):
            return message
        n, self.n = self.n, self.n + 1
        if n % 4 == 3:                       # 3 in 4 get a closer
            return message
        sensitive = _SENSITIVE.search(text)
        cat = self.category(text, message)
        if cat == "fallback" and message.startswith(_OPENERS) and not sensitive:
            return message                   # "Got it, …" + "Got it." would say it twice
        pool = GENTLE if sensitive else CLOSERS[cat]
        line = pool[n % len(pool)]
        if line == self._last:
            line = pool[(n + 1) % len(pool)]
        if line == self._last:               # a one-line pool: say nothing rather than repeat
            return message
        self._last = line
        name = self._name()
        if name and n % 4 == 0:              # about every 4th reply, never twice running
            line = f"{line[:-1]}, {name}{line[-1]}"
        return f"{message} {line}"
