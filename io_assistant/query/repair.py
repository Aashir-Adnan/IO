"""Deterministic repairs for a weak plan (rules/llm-boundaries.md: the model
proposes, Python decides). The local 4B planner often picks a target, kind or
domain that no row has ("kind: book" for a list stored as `to_read`, target
"place" for "where did I park the car"). Two helpers, no model call:

- `bind_list`: a question that names a registered list ("What books do I have
  to read?" -> Books to read) is answered from that list's kind, whatever kind
  and domain the planner guessed.
- `relaxations`: when the plan finds nothing, the same question with its guessed
  filters dropped one step at a time (domain, then kind, then the target
  itself, then the planner's topic words for the question's own), so a wrong guess costs a retry, not the answer.
"""
from __future__ import annotations

import re
from collections.abc import Iterator

from sqlalchemy import select

from io_assistant.db import models as m
from io_assistant.query.plan import SubQuery

__all__ = ["bind_list", "relaxations", "content_words"]

_STOP = set("""a an the my your our of to for in on at and or is are was were do does did have has
had i me you we it its what whats which who where when how many much any all list lists
there that this these those get got need want""".split())


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") else w


def content_words(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[a-z0-9]+", (text or "").lower())
            if w not in _STOP}


def bind_list(session, question: str, sq: SubQuery) -> SubQuery:
    """Point ``sq`` at the registered list the question names, if exactly one."""
    if sq.aggregation == "count" and sq.target_type != "record":
        return sq
    q = content_words(question)
    best: tuple[int, set[str]] = (0, set())
    slugs: dict[str, int] = {}
    for c in session.execute(select(m.Collection)).scalars():
        for cand in (c.name, *(c.synonyms or [])):
            w = content_words(cand.replace("_", " "))
            if w and w <= q and len(w) >= best[0]:
                if len(w) > best[0]:
                    slugs = {}
                best = (len(w), w)
                slugs[c.kind_slug] = len(w)
    if len(slugs) != 1:
        return sq
    return sq.model_copy(update={"target_type": "record", "kind_filter": list(slugs),
                                 "domain_filter": None, "entities": [],
                                 "semantic_hint": None})


def relaxations(sq: SubQuery, question: str) -> Iterator[SubQuery]:
    """Looser copies of ``sq``, tried in order until one finds rows."""
    seen = {sq.model_dump_json()}
    steps = [
        {"domain_filter": None},
        {"domain_filter": None, "kind_filter": None},
        {"domain_filter": None, "kind_filter": None, "target_type": "record",
         "aggregation": "list"},
        {"domain_filter": None, "kind_filter": None, "target_type": "record",
         "semantic_hint": question.strip(), "aggregation": "list"},
    ]
    for upd in steps:
        nxt = sq.model_copy(update=upd)
        key = nxt.model_dump_json()
        if key not in seen:
            seen.add(key)
            yield nxt
