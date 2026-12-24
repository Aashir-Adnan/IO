from __future__ import annotations

import re

from sqlalchemy import func, select

from io_assistant.db import models as m
from io_assistant.resolve.resolver import EntityResolver

__all__ = ["resolve_query_entities"]

_TYPES = ("person", "place", "item")


def resolve_query_entities(
    resolver: EntityResolver, session, names: list[str]
) -> dict[str, list[int]]:
    """Map each unresolved name to matched entity ids, keyed by entity type.
    Read-only: unmatched names contribute nothing."""
    out: dict[str, list[int]] = {
        "person": [], "place": [], "item": [], "occasion": [],
    }
    for name in names:
        for etype in _TYPES:
            eid = resolver.lookup(etype, name)
            if eid is not None and eid not in out[etype]:
                out[etype].append(eid)
        if not out["person"]:
            out["person"] += _by_role(session, name)
        occ = session.execute(
            select(m.Occasion.id).where(
                func.lower(m.Occasion.name) == name.lower()
            )
        ).scalars().first()
        if occ is not None and occ not in out["occasion"]:
            out["occasion"].append(occ)
    return out


def _by_role(session, name: str) -> list[int]:
    """"dentist" -> the one person whose notes say "my dentist". Only a
    single, word-bounded hit counts; two people with the role are not guessed."""
    word = re.sub(r"^(?:my|the|your)\s+", "", name.strip().lower())
    if len(word) < 4:
        return []
    ids = session.execute(
        select(m.Person.id).where(m.Person.notes.op("~*")(rf"\m{re.escape(word)}\M"))
    ).scalars().all()
    return list(ids) if len(ids) == 1 else []
