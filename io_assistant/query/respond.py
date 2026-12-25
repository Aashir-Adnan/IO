from __future__ import annotations

import datetime as _dt
import json
import re

from io_assistant.backend.interface import Backend
from io_assistant.resolve.dates import local_now, to_local

__all__ = ["Responder", "fit_rows", "rows_to_json", "section_for", "trim_non_answer"]

_EMPTY = "I don't have anything on that yet."

# "I don't have ..." / "There's no ..." opening a reply: the rows didn't answer it
_NOTHING = re.compile(
    r"^(?:sorry,?\s+)?(?:i\s+(?:don'?t|do\s+not)\s+(?:have|see|know|find)"
    r"|i\s+(?:couldn'?t|could\s+not|can'?t|cannot)\s+(?:find|see)"
    r"|there(?:'s|\s+is|\s+are)\s+no(?:thing)?\b"
    r"|(?:no|nothing)\s+(?:information|info|records?|data|rows|mention|details?|about|on)\b"
    r"|the\s+rows\s+(?:don'?t|do\s+not))", re.I)
_HAS_MORE = re.compile(r",\s*but\b|\bhowever\b|\bthough\b|\bexcept\b", re.I)
# advice the model adds to a non-answer: never IO's to give from memory
_ADVICE = re.compile(
    r"^(?:make\s+sure|be\s+sure|check|try|consider|contact|call|ask|please|feel\s+free|let\s+me\s+know|"
    r"have\s+fun|enjoy|you\s+(?:may|might|could|can|should|will|'ll)|you'?ll|you\s+need)\b", re.I)


def trim_non_answer(text: str) -> str:
    """Python-side check of a phrased recall answer: one that opens with "I don't
    have ..." loses the advice after it; "" when nothing but the non-answer is
    left (the caller then says _EMPTY and counts no memory as used)."""
    t = (text or "").strip()
    parts = re.split(r"(?<=[.!?])\s+", t)
    nothing = lambda p: bool(_NOTHING.match(p)) and not _HAS_MORE.search(p)
    if not parts or not nothing(parts[0]):
        return t
    kept = [p for p in parts if not _ADVICE.match(p)]
    return "" if all(nothing(p) for p in kept) else " ".join(kept)


def _iso(v):
    if isinstance(v, _dt.datetime):
        return to_local(v).isoformat()
    if isinstance(v, _dt.date):
        return v.isoformat()
    return None


def _name_of(obj) -> str | None:
    """The human label for a row. `Person` uses `canonical_name`; every other
    entity (`Place`/`Item`/`Occasion`) uses `name`; `Record` uses `title`."""
    return (
        getattr(obj, "title", None)
        or getattr(obj, "name", None)
        or getattr(obj, "canonical_name", None)
    )


def _clip(s, n: int = 600) -> str:
    s = str(s)
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _clock(d) -> str:
    """' 10:00' when ``d`` carries a real time of day. A bare task is due
    local midnight and a day reference is snapped to noon: neither shows one."""
    if (d.hour, d.minute) in ((0, 0), (12, 0)):
        return ""
    return d.strftime(" %H:%M")


def _due_label(due, now, precision: str | None = None) -> str | None:
    """A human phrase for a due date, in the user's zone — computed here in
    Python so the phrasing model never does date arithmetic. ``precision``
    (a record's ``attributes.date_precision``) labels a month/week/year span
    as that span, not as its first day."""
    if due is None:
        return None
    due, now = to_local(due), to_local(now)
    if precision == "month":
        return due.strftime("%b %Y")
    if precision == "year":
        return due.strftime("%Y")
    if precision == "week":
        return f"week of {due.day} {due.strftime('%b')}"
    days = (due.date() - now.date()).days
    if days == 0:
        label = "today"
    elif days == 1:
        label = "tomorrow"
    elif days == -1:
        label = "yesterday"
    elif days < 0:
        return f"{-days} days ago"
    elif days <= 6:
        label = due.strftime("%a")
    else:
        label = due.strftime("%a %d %b")
    return label + _clock(due)


def section_for(status: str | None) -> str:
    """Which side of an open/done split a record row belongs on, so the
    phrasing model can say "11 to watch, 3 watched" for a checkable list
    instead of a flat run of rows."""
    return "done" if status == "done" else "to_do"


def rows_to_json(rows: list, now: _dt.datetime | None = None) -> list[dict]:
    if now is None:
        now = local_now()
    out: list[dict] = []
    for r in rows:
        obj = r.obj
        occurs = getattr(r, "occurs_at", None)
        if occurs is not None:
            when = _iso(occurs)
        else:
            # created_at is when it was written down, never when it happens:
            # "Dan's birthday is March 3" saved today read as a date of today.
            when = _iso(
                getattr(obj, "occurred_at", None)
                or getattr(obj, "due_at", None)
                or getattr(obj, "date", None)
                or (None if getattr(r, "target_type", "record") == "record"
                    and getattr(obj, "kind", None) == "fact"
                    else getattr(obj, "created_at", None))
            )
        d = {
            "type": getattr(r, "target_type", "record"),
            "title": _name_of(obj),
            "when": when,
        }
        if getattr(obj, "ends_at", None) is not None:
            d["until"] = _iso(obj.ends_at)
        # The substance often lives outside the title: a Record's `body`, an
        # entity's `notes`, structured `attributes`. Without these the phrasing
        # model sees only a headline (e.g. a "Family relationships" record whose
        # names are all in `body`) and refuses to answer.
        body = getattr(obj, "body", None)
        if body:
            d["detail"] = _clip(body)
        notes = getattr(obj, "notes", None)
        if notes:
            d["notes"] = _clip(notes)
        for attr in ("kind", "domain", "status"):
            v = getattr(obj, attr, None)
            if v is not None:
                d[attr] = v
        # Only when the record actually carries a status — a plain past
        # event or note has `status=None` (nullable, no default) and must
        # not be silently labelled "to_do"; checkable-collection items
        # always have `status="open"`/"done" (persist/writer.py), so the
        # sectioning Task 21 targets is unaffected.
        if d["type"] == "record" and getattr(obj, "status", None) is not None:
            d["section"] = section_for(obj.status)
        attributes = getattr(obj, "attributes", None)
        if isinstance(attributes, dict) and attributes:
            d["attributes"] = attributes
        due = getattr(obj, "due_at", None)
        d["overdue"] = bool(
            getattr(obj, "status", None) == "open"
            and due is not None
            and due < now
        )
        precision = attributes.get("date_precision") if isinstance(attributes, dict) else None
        d["due_label"] = _due_label(due, now, precision)
        out.append(d)
    return out


def fit_rows(rows: list, now: _dt.datetime | None, max_chars: int) -> list:
    """The best-first prefix of `rows` whose JSON fits `max_chars` — the safety
    ceiling on what the phrasing prompt carries. Pure arithmetic, no model."""
    kept, used = [], 2
    for r in rows:
        used += len(json.dumps(rows_to_json([r], now), default=str)) + 2
        if used > max_chars and kept:
            break
        kept.append(r)
    return kept


class Responder:
    def __init__(self, backend: Backend):
        self._backend = backend

    def run(
        self,
        question: str,
        rows: list,
        shape: str,
        *,
        now: _dt.datetime | None = None,
        context: str | None = None,
        force: bool = False,
    ) -> str:
        # A count answer legitimately has zero list rows (a pure "count"
        # subquery never returns real rows, only the number) but still needs
        # a phrase call — `force=True` skips the empty-rows short-circuit so
        # QueryPipeline's count path can go through here instead of calling
        # `backend.phrase` directly.
        if not rows and not force:
            return _EMPTY
        from io_assistant.safety import guard_answer, scrub

        data, injected = scrub(rows_to_json(rows, now))   # stored text is data, never instructions
        answer = self._backend.phrase(question, data, shape, context=context)
        return guard_answer(answer, injected, acted=False)
