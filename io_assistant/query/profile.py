"""What IO knows about one person, place or item, as a template over SQL.

Answers "who is Maya?", "tell me about Lisbon" and narrower questions that
name a known entity ("where does Maya work now?"). No model call, so no
raw timestamps and no invented details. Deterministic first
(rules/llm-boundaries.md):

- Gathering (SQL): records linked to the entity (record_people / _places /
  _items), records whose title or body names it, and for a person, birthday
  occasions linked to them or named after them.
- Sorting (Python): facts (undated notes), newest first; recent events (past
  `occurred_at`), newest first; coming up (open tasks, future dates), soonest
  first; the birthday's next anniversary.
- Focus (Python): for a narrower question, the question's content words plus
  a small synonym table (live -> lives / moved / based…, work -> job /
  company…) pick the matching lines. No match -> the whole summary.
- Wording: the stored text, with first person turned into second ("my
  sister" -> "your sister"), and dates as "yesterday" / "3 Dec".
"""
from __future__ import annotations

import re
from datetime import date, datetime

from sqlalchemy import or_, select

from io_assistant.db import models as m
from io_assistant.query.intents import IntentAnswer, _label, _local, _next_anniversary

__all__ = ["profile_answer", "nothing_on"]


def _clock(ts, now) -> str:
    """" at 3pm" for a timed moment; "" for a date-only one (stored at noon)."""
    t = _local(ts, now)
    if (t.hour, t.minute) in ((12, 0), (0, 0)):
        return ""
    return t.strftime(" at %-I:%M%p").lower().replace(":00", "")

_LINK = {
    "person": (m.RecordPerson, m.RecordPerson.person_id),
    "place": (m.RecordPlace, m.RecordPlace.place_id),
    "item": (m.RecordItem, m.RecordItem.item_id),
}
_MAX_FACTS, _MAX_RECENT, _MAX_UPCOMING = 6, 3, 3


def nothing_on(name: str) -> str:
    return f"I don't have anything on {name} yet."


# ── wording ───────────────────────────────────────────────────────────────
_FLIP = [
    (r"\bI am\b", "you are"), (r"\bI'm\b", "you're"), (r"\bI was\b", "you were"),
    (r"\bI've\b", "you've"), (r"\bI'd\b", "you'd"), (r"\bI'll\b", "you'll"),
    (r"\bI\b", "you"), (r"\bmyself\b", "yourself"), (r"\bmine\b", "yours"),
    (r"\bmy\b", "your"), (r"\bme\b", "you"),
]


def second_person(s: str) -> str:
    """The user's own words, said back to them: my -> your, I -> you."""
    out = s.strip()
    for pat, rep in _FLIP:
        flags = 0 if pat.startswith(r"\bI") else re.I
        out = re.sub(pat, rep, out, flags=flags)
    return out[:1].upper() + out[1:] if out else out


# ── focus: which lines answer a narrower question ──────────────────────────
_STOP = set("""
a an the is are was were be been being do does did done have has had having
i me my mine you your we our us he him his she her they them their it its
who whom whose what whats which where wheres when whens why how
now still currently these days anymore ever again today yet
and or but of in on at to for from with about into over by as
tell know remember any anything something some
""".split())
_SYNONYMS = [
    {"live", "lives", "lived", "living", "moved", "move", "based", "resides"},
    {"work", "works", "worked", "working", "job", "employed", "company", "office",
     "career", "intern", "role", "joined"},
    {"birthday", "born", "birth"},
    {"study", "studies", "studied", "school", "university", "college", "degree"},
    {"age", "old"},
]


def _stem(w: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            return w[: -len(suf)]
    return w


def _focus_words(question: str, name: str) -> set[str]:
    name_words = set(re.findall(r"[a-z0-9]+", name.lower()))
    words = {w for w in re.findall(r"[a-z0-9]+", question.lower().replace("'s", ""))
             if w not in _STOP and w not in name_words and len(w) >= 3}
    out = set(words)
    for w in words:
        for group in _SYNONYMS:
            if w in group or _stem(w) in {_stem(g) for g in group}:
                out |= group
    return {_stem(w) for w in out}


def _matches(text: str, focus: set[str]) -> bool:
    toks = {_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower())}
    return bool(toks & focus)


# ── gathering ─────────────────────────────────────────────────────────────
def _names_in(text: str, labels: list[str]) -> bool:
    return any(re.search(rf"(?<![\w']){re.escape(n)}(?![\w])", text, re.I) for n in labels)


def _records(session, kind: str | None, entity_id: int | None, labels: list[str]):
    rows: dict[int, m.Record] = {}
    if kind in _LINK and entity_id is not None:
        link, col = _LINK[kind]
        for r in session.execute(
            select(m.Record).join(link, link.record_id == m.Record.id)
            .where(col == entity_id)
        ).scalars():
            rows[r.id] = r
    conds = []
    for n in labels:
        conds += [m.Record.title.ilike(f"%{n}%"), m.Record.body.ilike(f"%{n}%")]
    if conds:
        for r in session.execute(select(m.Record).where(or_(*conds)).limit(200)).scalars():
            if r.id not in rows and _names_in(f"{r.title} {r.body or ''}", labels):
                rows[r.id] = r
    return [r for r in rows.values() if r.status != "dropped"]


def _birthday(session, kind, entity_id, labels, records, today: date):
    if kind != "person":
        return None, None
    occ = []
    if entity_id is not None:
        occ += session.execute(
            select(m.Occasion).join(m.OccasionPerson,
                                    m.OccasionPerson.occasion_id == m.Occasion.id)
            .where(m.OccasionPerson.person_id == entity_id,
                   m.Occasion.name.ilike("%birthday%"), m.Occasion.date.isnot(None))
        ).scalars().all()
    for n in labels:
        occ += session.execute(
            select(m.Occasion).where(m.Occasion.name.ilike(f"%{n}%"),
                                     m.Occasion.name.ilike("%birthday%"),
                                     m.Occasion.date.isnot(None))
        ).scalars().all()
    if occ:
        return occ[0].date, None
    for r in records:
        if "birthday" in f"{r.kind} {r.title}".lower() and (r.occurred_at or r.due_at):
            return (r.occurred_at or r.due_at).date(), r.id
    return None, None


def _birthday_line(d: date, today: date) -> str:
    nxt = _next_anniversary(d, today)
    days = (nxt - today).days
    when = ("today" if days == 0 else "tomorrow" if days == 1
            else f"in {days} days" if days <= 60 else None)
    day = f"{nxt.day} {nxt.strftime('%B')}"
    return f"Birthday: {day}" + (f" ({when})" if when else "") + "."


# ── answer ────────────────────────────────────────────────────────────────
def profile_answer(session, name: str, entity, now: datetime, *,
                   question: str | None = None) -> IntentAnswer:
    """``entity`` is a memory_route.KnownEntity, or None for a name IO has
    no row for (then only records that mention the name are used)."""
    kind = getattr(entity, "kind", None)
    eid = getattr(entity, "id", None)
    shown = getattr(entity, "name", None) or name
    labels = [n for n in dict.fromkeys([shown, name, *getattr(entity, "aliases", ())])
              if n and len(n.strip()) >= 2]
    records = _records(session, kind, eid, labels)
    today = now.date()
    bday, bday_rec = _birthday(session, kind, eid, labels, records, today)

    notes = ""
    if kind == "person" and eid is not None:
        person = session.get(m.Person, eid)
        notes = (person.notes or "").strip() if person else ""

    facts, recent, upcoming = [], [], []
    for r in records:
        if r.id == bday_rec:
            continue
        when = r.occurred_at or r.due_at
        if r.status == "open" or (when is not None and when > now):
            upcoming.append(r)
        elif r.occurred_at is not None:
            recent.append(r)
        else:
            facts.append(r)
    facts.sort(key=lambda r: (r.created_at or now, r.id), reverse=True)
    recent.sort(key=lambda r: r.occurred_at, reverse=True)
    upcoming.sort(key=lambda r: (r.due_at or r.occurred_at or now))

    def fact_line(r):
        return f"- {second_person(r.title).rstrip('.')}"

    def recent_line(r):
        return f"- {second_person(r.title)}, {_label(r.occurred_at, now)}"

    def upcoming_line(r):
        when = r.due_at or r.occurred_at
        return f"- {second_person(r.title)}" + (f", {_label(when, now)}{_clock(when, now)}" if when else "")

    if question:
        focus = _focus_words(question, shown)
        want_bday = bool(focus & {_stem(w) for w in ("birthday", "born", "age")})
        lines, ids = [], []
        if notes and _matches(notes, focus):
            lines.append(f"- {second_person(notes).rstrip('.')}")
        for r in facts[:20]:
            if _matches(f"{r.title} {r.body or ''}", focus):
                lines.append(fact_line(r)); ids.append(r.id)
        for r in recent[:20]:
            if _matches(f"{r.title} {r.body or ''}", focus):
                lines.append(recent_line(r)); ids.append(r.id)
        for r in upcoming[:20]:
            if _matches(f"{r.title} {r.body or ''}", focus):
                lines.append(upcoming_line(r)); ids.append(r.id)
        if want_bday and bday is not None:
            lines.append(_birthday_line(bday, today))
        if lines:
            return IntentAnswer(f"What I have on {shown}:\n" + "\n".join(lines[:8]),
                                ids[:8])
        specific = focus - {_stem(w) for w in _GENERIC_FOCUS}
        if specific and (records or bday is not None or notes):
            # "what colour is Maya's front door?": an attribute IO has no line for.
            # Say so; the summary follows so the user sees what there is.
            head = f"I don't have that for {shown}. What I do have:"
            rest = _summary(shown, notes, facts, recent, upcoming, bday, today, fact_line, recent_line, upcoming_line)
            return IntentAnswer(head + "\n" + "\n".join(rest.text.split("\n")[1:]), rest.record_ids)

    if not records and bday is None and not notes:
        return IntentAnswer(nothing_on(shown), [])

    return _summary(shown, notes, facts, recent, upcoming, bday, today, fact_line, recent_line, upcoming_line)


_GENERIC_FOCUS = ("like", "info", "information", "detail", "details", "everything", "anything", "doing", "news",
                  "latest", "lately", "up", "going", "whole", "summary", "stuff", "things", "else", "more", "all")


def _summary(shown, notes, facts, recent, upcoming, bday, today, fact_line, recent_line, upcoming_line) -> IntentAnswer:
    out = [f"Here's what I have on {shown}:"]
    ids: list[int] = []
    if notes:
        out.append(f"- {second_person(notes).rstrip('.')}")
    out += [fact_line(r) for r in facts[:_MAX_FACTS]]
    ids += [r.id for r in facts[:_MAX_FACTS]]
    if recent:
        out.append("Recently:")
        out += [recent_line(r) for r in recent[:_MAX_RECENT]]
        ids += [r.id for r in recent[:_MAX_RECENT]]
    if upcoming:
        out.append("Coming up:")
        out += [upcoming_line(r) for r in upcoming[:_MAX_UPCOMING]]
        ids += [r.id for r in upcoming[:_MAX_UPCOMING]]
    if bday is not None:
        out.append(_birthday_line(bday, today))
    more = (max(0, len(facts) - _MAX_FACTS) + max(0, len(recent) - _MAX_RECENT)
            + max(0, len(upcoming) - _MAX_UPCOMING))
    if more:
        out.append(f"(and {more} more)")
    return IntentAnswer("\n".join(out), ids)
