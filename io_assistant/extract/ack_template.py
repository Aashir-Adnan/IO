"""The store acknowledgement, as a template over what persist_store wrote.

Deterministic first (rules/llm-boundaries.md): every fact in the reply is
already known in Python, so no model call. One clause per saved record (or
occasion saved without a record), in the second person, with a few wordings
rotated by record id so replies don't all read alike. Never a fact the record
lacks (no date unless it has one):

- open task with a due date   -> "Okay, I'll remind you to call the dentist tomorrow."
- open task, no date          -> "Got it, call the dentist is on your to-do list."
- item on a learned list       -> "Added milk to your shopping list."
- event / anything dated       -> "Sounds good, lunch with Ali at Monal is down for today."
- occasion on its own          -> "Got it, Ali's birthday is on Sun 20 Dec."
- anything else                -> "Got it, <title>."
Several records read as one sentence: "Okay, <a>, and <b>."
"""
from __future__ import annotations

import re
from datetime import date, datetime

from sqlalchemy import select

from io_assistant.db import models as m

__all__ = ["ack_text", "day_label"]


def day_label(d: date, today: date) -> str:
    """'today' / 'tomorrow' / 'yesterday' / 'Fri' (this week) / 'Sun 20 Dec'."""
    days = (d - today).days
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if days == -1:
        return "yesterday"
    if 1 < days <= 6:
        return d.strftime("%a")
    return d.strftime("%a %d %b").replace(" 0", " ")


def _local_date(ts: datetime, now: datetime) -> date:
    return ts.astimezone(now.tzinfo).date() if now.tzinfo else ts.date()


def _names(session, link, link_eid, ent_id, ent_name, rid) -> list[str]:
    return [n for (n,) in session.execute(
        select(ent_name).join(link, link_eid == ent_id).where(link.record_id == rid)
    ).all()]


_OPEN = ["Okay", "Got it", "Sure"]
_VERBS = frozenset(
    "call text email message phone ring buy get pick grab order pay book send ask tell bring take drop return "
    "finish submit renew clean fix check cancel schedule plan prepare pack water feed walk review read print "
    "charge update make write file sign cook wash book remember follow talk speak visit see meet go do "
    "register apply organise organize sort reply respond confirm collect post mail fill change set".split())


def _on(day: str) -> str:
    return day if day in ("today", "tomorrow", "yesterday") else f"on {day}"


def _when_clause(subject: str, ts: datetime, now: datetime, k: int) -> str:
    day = day_label(_local_date(ts, now), now.date())
    if _local_date(ts, now) < now.date():
        return f"{subject} was {_on(day)}"
    return (f"{subject} is down for {day}", f"{subject} is {_on(day)}", f"I've got {subject} down for {day}")[k % 3]


def _record_body(session, rec, now: datetime, k: int) -> str:
    """One record as a clause with no capital, opener or full stop (joined by ack_text)."""
    from io_assistant.route.context import waiting_body
    if (waiting := waiting_body(rec)) is not None:
        return waiting
    title = rec.title.strip().rstrip(".")
    if rec.status == "open" and rec.due_at is not None:
        if _local_date(rec.due_at, now) < now.date():
            return f"{title} is down as due {_on(day_label(_local_date(rec.due_at, now), now.date()))}"
        if title.split(" ")[0].lower() in _VERBS:
            return f"I'll remind you to {title} {_on(day_label(_local_date(rec.due_at, now), now.date()))}"
        return _when_clause(title, rec.due_at, now, k)
    if rec.status == "open" and rec.kind == "task":
        return (f"“{title}” is on your to-do list", f"I've added “{title}” to your to-do list",
                f"“{title}” is down on your to-do list")[k % 3]
    coll = session.execute(
        select(m.Collection).where(m.Collection.kind_slug == rec.kind)).scalar_one_or_none()
    if coll is not None:
        name = re.sub(r"[_-]+", " ", coll.name).strip()
        if not name.lower().endswith(("list", "s")):
            name += " list"
        return (f"I've added {title} to your {name}", f"{title} is on your {name} now",
                f"I've put {title} on your {name}")[k % 3]
    tail = ""
    low = title.lower()
    people = [n for n in _names(session, m.RecordPerson, m.RecordPerson.person_id,
                                m.Person.id, m.Person.canonical_name, rec.id)
              if n.lower() not in low]
    if people:
        tail += " with " + ", ".join(people)
    places = _names(session, m.RecordPlace, m.RecordPlace.place_id, m.Place.id,
                    m.Place.name, rec.id)
    places = [p for p in places if p.lower() not in low]
    if places:
        tail += " at " + ", ".join(places)
    when = rec.occurred_at or rec.due_at
    if when is not None:
        return _when_clause(title + tail, when, now, k)
    return title + tail


def _join(bodies: list[str]) -> str:
    return bodies[0] if len(bodies) == 1 else ", ".join(bodies[:-1]) + (", and " if len(bodies) > 2 else " and ") + bodies[-1]


def _sentence(bodies: list[str], k: int) -> str:
    """The reply: an opener, then every record's clause as one flowing sentence."""
    if not bodies:
        return "Saved."
    first = bodies[0]
    if len(bodies) == 1 and k % 4 == 3 and first.startswith("I've added "):   # "Added milk to your list."
        return "Added " + first[len("I've added "):] + "."
    return f"{_OPEN[k % 3]}, {_join(bodies)}."


def ack_text(session, result, extraction, now: datetime) -> str:
    bodies: list[str] = []
    linked_occasions: set[str] = set()
    key = 0
    for rid in getattr(result, "record_ids", []) or []:
        rec = session.get(m.Record, rid)
        if rec is None:
            continue
        key = key or rid
        bodies.append(_record_body(session, rec, now, rid))
        linked_occasions |= {n.lower() for n in _names(
            session, m.RecordOccasion, m.RecordOccasion.occasion_id, m.Occasion.id,
            m.Occasion.name, rid)}
    for occ in getattr(extraction, "occasions", []) or []:
        if occ.name.lower() in linked_occasions:
            continue
        row = session.execute(
            select(m.Occasion).where(m.Occasion.name.ilike(occ.name))
        ).scalars().first()
        if row is not None and row.date:
            bodies.append(f"{occ.name} is {_on(day_label(row.date, now.date()))}")
        else:
            bodies.append(f"I've noted {occ.name}")
        key = key or (row.id if row is not None else 0)
    return _sentence(bodies, key)
