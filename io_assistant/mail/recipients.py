"""Recipient validation for anything IO sends. An address is allowed only if
the user typed it or it came from their own mailbox (a sender/recipient IO just
found) — never one the model made up."""
from __future__ import annotations

import re

MAX_RECIPIENTS = 5
_ADDR = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def addresses_in(text: str) -> set[str]:
    return {a.lower() for a in _ADDR.findall(text or "")}


def valid(addr: str) -> bool:
    return bool(_ADDR.fullmatch(addr or ""))


def check(to, allowed: set[str]) -> str | None:
    """None if every recipient is a well-formed address the user offered or
    the mailbox showed; else the reason, as a user-facing sentence."""
    to = list(to or ())
    if not to:
        return "I don't have an address to send it to."
    if len(to) > MAX_RECIPIENTS:
        return f"I can send to at most {MAX_RECIPIENTS} people at once."
    for a in to:
        if not valid(a):
            return f"\"{a}\" isn't a valid email address."
        if a.lower() not in allowed:
            return f"{a} isn't an address you gave me or one from your mail, so I won't send to it."
    return None
