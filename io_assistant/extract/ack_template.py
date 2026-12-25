"""The store acknowledgement, as a template over what persist_store wrote.

Deterministic first (rules/llm-boundaries.md): every fact in the reply is
already known in Python, so no model call. One clause per saved record (or
occasion saved without a record):

- open task with a due date   -> "Got it: call the dentist, due tomorrow."
- item on a learned list       -> "Added milk to your shopping list."
- event / anything dated       -> "Noted: lunch with Ali at Monal, today."
- occasion on its own          -> "Noted: Ali's birthday, Sun 20 Dec."
- anything else                -> "Noted: <title>."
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


def _record_clause(session, rec, now: datetime) -> str:
    today = now.date()
    title = rec.title.strip().rstrip(".")
    from io_assistant.route.context import waiting_clause
    if (waiting := waiting_clause(rec)) is not None:
        return waiting
    if rec.status == "open" and rec.due_at is not None:
        return f"Got it: {title}, due {day_label(_local_date(rec.due_at, now), today)}."
    if rec.status == "open" and rec.kind == "task":
        return f"Got it: {title}."
    coll = session.execute(
        select(m.Collection).where(m.Collection.kind_slug == rec.kind)).scalar_one_or_none()
    if coll is not None:
        name = re.sub(r"[_-]+", " ", coll.name).strip()
        if not name.lower().endswith(("list", "s")):
            name += " list"
        return f"Added {title} to your {name}."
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
    if rec.occurred_at is not None:
        tail += ", " + day_label(_local_date(rec.occurred_at, now), today)
    elif rec.due_at is not None:
        tail += ", " + day_label(_local_date(rec.due_at, now), today)
    return f"Noted: {title}{tail}."


def ack_text(session, result, extraction, now: datetime) -> str:
    clauses: list[str] = []
    linked_occasions: set[str] = set()
    for rid in getattr(result, "record_ids", []) or []:
        rec = session.get(m.Record, rid)
        if rec is None:
            continue
        clauses.append(_record_clause(session, rec, now))
        linked_occasions |= {n.lower() for n in _names(
            session, m.RecordOccasion, m.RecordOccasion.occasion_id, m.Occasion.id,
            m.Occasion.name, rid)}
    for occ in getattr(extraction, "occasions", []) or []:
        if occ.name.lower() in linked_occasions:
            continue
        row = session.execute(
            select(m.Occasion).where(m.Occasion.name.ilike(occ.name))
        ).scalars().first()
        when = (", " + day_label(row.date, now.date())) if row is not None and row.date else ""
        clauses.append(f"Noted: {occ.name}{when}.")
    return " ".join(clauses) or "Saved."
