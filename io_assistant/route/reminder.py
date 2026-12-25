"""Deterministic reminder requests ("can you remind me to get toothpaste the
next time I go for grocery?"). No model (rules/llm-boundaries.md).

A request to be reminded is a write, never a recall question, however politely
it is put ("can you", "could you", "please", a trailing "?"). It is stored as
an open task; an event trigger ("next time I go …", "when I get to …") has no
date and stays in the title. If the user has a grocery / shopping list and the
task is a shopping item, it goes on that list instead (still open, so it shows
up in the to-do count).
"""
from __future__ import annotations

import re

from io_assistant.models_domain import ExtractedCollection, ExtractedRecord
from io_assistant.resolve.typos import fix_typos

__all__ = ["is_reminder_request", "shape_reminder"]

_POLITE = (r"(?:(?:hey\s+|ok(?:ay)?\s+)?io[,:\s]+)?(?:so\s+|and\s+|also\s+)?"
           r"(?:(?:can|could|would|will)\s+you\s+(?:(?:please|possibly|kindly|just|maybe|perhaps)\s+)*|please\s+"
           r"|i(?:'d|\s+would)\s+like\s+you\s+to\s+|i\s+want\s+you\s+to\s+)?(?:please\s+)?")
_TRIGGER = (r"(?:(?:the\s+)?next\s+time\s+(?:i|we)\b"
            r"|(?:when|whenever|once|as\s+soon\s+as)\s+(?:i|we)\b)")
_VERB = (r"(?:remind\s+me|don'?t\s+let\s+me\s+forget|do\s+not\s+let\s+me\s+forget|remember\s+to"
         # verb + "me" + reminder sense: alert/ping/nudge/notify/prompt me
         r"|(?:alert|ping|nudge|notify|prompt|buzz)\s+me"
         # (set|get|create|make|add|give me|can I get) a reminder [for|on|to]
         r"|(?:(?:set|get|create|make|add|schedule|put\s+in|give\s+me)|(?:can|could|may)\s+i\s+(?:get|have))"
         r"\s+(?:me\s+)?(?:a\s+|another\s+)?reminder(?:\s+(?:for|on|at|to|that))?)")
_REMIND = re.compile(
    rf"^\s*{_POLITE}(?:{_VERB}(?!\s+(?:about|who|what|where|when(?!\s+(?:i|we)\b)|which|how|why|whom|whose)\b)"
    r"|don'?t\s+forget\b|do\s+not\s+forget\b)", re.I)
# "next time I go to the shop I need to get milk": a trigger lead plus an action
_TRIGGER_LEAD = re.compile(
    rf"^\s*{_POLITE}{_TRIGGER}[^?]*\b(?:need\s+to|have\s+to|got\s+to|gotta|should|must|"
    r"remember|don'?t\s+forget|buy|get|pick\s+up|grab|call|ask|take|bring)\b[^?]*$", re.I)
_TRIGGER_PHRASE = re.compile(rf"{_TRIGGER}[^,.;?!]*", re.I)
_LEAD = re.compile(
    rf"^\s*{_POLITE}(?:{_VERB}|don'?t\s+forget|do\s+not\s+forget)\s*(?:to\s+)?", re.I)
_SHOP_VERB = re.compile(r"^(?:to\s+)?(?:get|buy|pick\s+up|grab|order)\s+(?:some\s+|a\s+|an\s+|the\s+)?",
                        re.I)
_SHOPPING = re.compile(r"\b(?:groceries|grocery|supermarket|shopping|shops?|store|market)\b", re.I)


def is_reminder_request(text: str) -> bool:
    from io_assistant.route.context import has_trigger
    t = fix_typos(text or "").strip()
    return bool(t) and bool(_REMIND.match(t) or _TRIGGER_LEAD.match(t) or has_trigger(t))


def _trigger(text: str) -> str | None:
    mt = _TRIGGER_PHRASE.search(text)
    if not mt:
        return None
    return re.sub(r"^the\s+", "", mt.group(0).strip(), flags=re.I) or None


def _what(text: str, trigger: str | None) -> str:
    t = _LEAD.sub("", text.strip(), count=1)
    if trigger:
        t = re.sub(r"\b(?:the\s+)?" + re.escape(trigger), "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" ,.;?!")


def shape_reminder(session, extraction, text: str):
    """Make ``extraction`` a single open task (or list item) for a reminder
    request. Mutates and returns it; the model's own title is kept when it
    gave one, the trigger phrase is appended to it, and the task is built here
    when the model returned nothing."""
    from io_assistant.collections.registry import resolve_collection
    from io_assistant.models_domain import ExtractionResult
    from io_assistant.route.context import parse_trigger, shape_trigger

    if parse_trigger(fix_typos(text)) is not None:     # a list / person / place context
        return shape_trigger(session, extraction, text)
    if extraction is None:
        extraction = ExtractionResult()
    text = fix_typos(text)
    trigger = _trigger(text)
    rec = next((r for r in extraction.records), None)
    if rec is None:
        what = _what(text, trigger)
        if not what:
            return extraction
        rec = ExtractedRecord(kind="task", title=what, status="open", confidence=0.9)
        extraction.records.append(rec)
    if not extraction.records or rec.collection is None:
        rec.kind, rec.status = "task", "open"
    if trigger:
        rec.attributes = {**(rec.attributes or {}), "trigger": trigger}
    if trigger and trigger.lower() not in rec.title.lower() \
            and "next time" not in rec.title.lower():
        rec.title = f"{rec.title.strip().rstrip('.')} ({trigger})"
    if trigger and not rec.due_phrase and _SHOPPING.search(trigger + " " + text) \
            and rec.collection is None:
        item = _SHOP_VERB.sub("", _what(text, trigger))
        coll = next((c for c in (resolve_collection(session, p) for p in
                                 ("grocery list", "shopping list", "groceries")) if c), None)
        if coll is not None and item:
            rec.kind, rec.title, rec.body = coll.kind_slug, item, trigger
            rec.collection = ExtractedCollection(
                name=coll.name, checkable=bool((coll.field_hint or {}).get("checkable")))
    return extraction
