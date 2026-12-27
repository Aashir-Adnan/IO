from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select

import re

from io_assistant import cache as _cache
from io_assistant.config import QueryConfig, ResolverConfig
from io_assistant.db import models as m
from io_assistant.query.entities import resolve_query_entities
from io_assistant.query.planner import Planner
from io_assistant.query.rank import rank
from io_assistant.query.repair import bind_list, relaxations
from io_assistant.query.recur import expand_recurrences
from io_assistant.query.cited import cited_ids
from io_assistant.query.respond import _EMPTY, Responder, fit_rows, trim_non_answer
from io_assistant.query.retrieve import pop_count, retrieve_subquery
from io_assistant.progress import emit as _emit
from io_assistant.resolve.resolver import EntityResolver

__all__ = ["QueryAnswer", "QueryPipeline", "RecordRef"]

_CHARS_PER_TOKEN = 3       # conservative, same as agent/loop.py
_HOW_MANY = re.compile(r"\bhow many\b|\bnumber of\b|\bcount\b(?!\s+(?:to|from|down|backwards?)\b)", re.I)  # "count to three" is no tally


@dataclass
class RecordRef:
    record_id: int
    kind: str
    domain: str | None
    title: str
    status: str | None
    when: datetime | None
    due: datetime | None


@dataclass
class QueryAnswer:
    text: str
    shape: str
    n_rows: int                 # rows the phrasing model saw
    total_rows: int = 0         # rows that matched (>= n_rows)
    source_record_ids: list[int] = field(default_factory=list)
    list_records: list[RecordRef] = field(default_factory=list)
    count: int | None = None
    cached: bool = False        # served from the answer cache (no model call)
    time_stable: bool = True    # False: worded by the clock, never cached


def _project(session, rows) -> list[RecordRef]:
    seen: dict[int, None] = {}
    for r in rows:
        if getattr(r, "target_type", "record") == "record":
            seen.setdefault(r.obj.id, None)
    ids = list(seen)
    if not ids:
        return []
    by_id = {
        rec.id: rec
        for rec in session.execute(
            select(m.Record).where(m.Record.id.in_(ids))
        ).scalars().all()
    }
    out: list[RecordRef] = []
    for rid in ids:
        rec = by_id.get(rid)
        if rec is None:
            continue
        out.append(RecordRef(
            record_id=rec.id, kind=rec.kind, domain=rec.domain, title=rec.title,
            status=rec.status, when=rec.occurred_at, due=rec.due_at,
        ))
    return out


class QueryPipeline:
    def __init__(self, backend, embedder, resolver_cfg: ResolverConfig,
                 query_cfg: QueryConfig | None = None, num_ctx: int = 16384, cache=None):
        self._qcfg = query_cfg or QueryConfig()
        self._max_chars = int(num_ctx * _CHARS_PER_TOKEN * self._qcfg.ctx_fraction)
        self._backend = backend
        self._embedder = embedder
        self._cfg = resolver_cfg
        self._cache = cache            # cache.Caches or None
        self._salt = _cache.digest(getattr(backend, "_model", ""), num_ctx,
                                   self._qcfg.min_score, self._qcfg.ctx_fraction)

    def _retrieve(self, session, embedder, sq, ids, now):
        rows = retrieve_subquery(session, embedder, sq, ids, now, self._qcfg.min_score)
        # A named person / place / occasion IO has no row for: the unfiltered
        # table is not an answer ("dentist" must not list everyone).
        if (sq.target_type != "record" and sq.aggregation != "count"
                and sq.entities and not ids.get(sq.target_type)):
            return []
        return rows

    def answer(
        self, session, question: str, now: datetime, *, context: str | None = None
    ) -> QueryAnswer:
        """Read-only memory answer, served from the answer cache when the
        question, the conversation, the date and ALL memory data are unchanged
        (cache.py has the invalidation rules)."""
        c = self._cache.answer if self._cache is not None else None
        key = None
        if c is not None and c.size:
            key = _cache.answer_key(question, context, now, _cache.fingerprint(session), self._salt)
            hit = c.get(key) if key is not None else None
            if hit is not None:
                _emit("Answer from cache", "instant")
                out = copy.deepcopy(hit)
                out.cached = True
                return out
        out = self._answer(session, question, now, context=context)
        if key is not None and out.time_stable:
            c.put(key, copy.deepcopy(out))
        return out

    def _answer(
        self, session, question: str, now: datetime, *, context: str | None = None
    ) -> QueryAnswer:
        from io_assistant.collections.registry import routing_preamble

        embedder = self._embedder
        plan_ctx = routing_preamble(session) + (context or "") or None
        plan = Planner(self._backend).run(question, now, context=plan_ctx)
        _emit("Retrieval plan ready",
              f"{len(plan.subqueries)} subquery(ies), "
              f"target {plan.subqueries[0].target_type if plan.subqueries else '?'}")

        groups = []
        starts: list[datetime] = []
        ends: list[datetime] = []
        count: int | None = None
        counted = False                 # a SQL count moves with the clock (roll-forward): not cached
        for sq in plan.subqueries:
            resolver = EntityResolver(session, embedder, self._cfg)
            _emit("Resolving people & places", ", ".join(sq.entities) or "—")
            planned = sq
            sq = bind_list(session, question, sq)
            ids = resolve_query_entities(resolver, session, sq.entities)
            rows = self._retrieve(session, embedder, sq, ids, now)
            # an empty named list is empty: nothing to relax toward
            if not rows and sq.aggregation != "count" and sq is planned:
                for looser in relaxations(sq, question):
                    rows = self._retrieve(session, embedder, looser, ids, now)
                    if rows:
                        break
            # A "count" subquery's result is a synthetic `_Count` carrier, not
            # a real row — pop it out here, before `rank()`, so it never gets
            # scored (it has no date and would rank like a very old row),
            # merged, or recurrence-expanded. See retrieve.py::pop_count.
            c, rows = pop_count(rows)
            if c is not None:
                count = c
                counted = True
            groups.append(rows)
            if sq.time_window is not None:
                if sq.time_window.start is not None:
                    starts.append(sq.time_window.start)
                if sq.time_window.end is not None:
                    ends.append(sq.time_window.end)

        ranked = rank(groups, now, min_score=self._qcfg.min_score)

        lo = min(starts, default=None)
        hi = max(ends, default=None)
        expanded = expand_recurrences(ranked, lo, hi, now=now)
        expanded.sort(key=lambda r: r.score, reverse=True)
        total = len(expanded)
        stable = _cache.time_stable(expanded, now) and not counted
        if count is None and _HOW_MANY.search(question):
            count = total   # counted from the full filtered set, never the prompt's
        data_rows = fit_rows(expanded, now, self._max_chars)

        _emit("Writing the answer", f"{len(data_rows)} row(s) matched")
        if count is not None:
            # The phrasing model states the number, not counts rows itself.
            # `force=True` because a pure count subquery has no list rows at
            # all — Responder.run's usual "no rows -> empty answer"
            # short-circuit must not fire here.
            count_question = f"{question} (there are {count} matching items)"
            text = Responder(self._backend).run(
                count_question, data_rows, plan.answer_shape, now=now,
                context=context, force=True,
            )
        else:
            text = Responder(self._backend).run(
                question, data_rows, plan.answer_shape, now=now, context=context
            )
            if data_rows and not trim_non_answer(text):
                # the rows didn't answer it: say so, and no memory was used
                return QueryAnswer(text=_EMPTY, shape="text", n_rows=0, total_rows=0,
                                   source_record_ids=[], list_records=[], count=None,
                                   time_stable=stable)
            text = trim_non_answer(text) or text
        shown_ids = {r.record_id for r in _project(session, data_rows)}
        record_refs = _project(session, expanded)
        if count is None:      # the card counts the rows the answer used, not the prompt's
            shown_ids &= set(cited_ids(text, [(r.record_id, r.title) for r in record_refs
                                              if r.record_id in shown_ids]))
        if len(data_rows) < total and (shown_ids or count is not None):
            text += (f"\n\n(Showing {len(data_rows)} of {total} matches, "
                     "the most relevant first.)")
        return QueryAnswer(
            text=text,
            shape=plan.answer_shape,
            n_rows=len(data_rows),
            total_rows=total,
            source_record_ids=[r.record_id for r in record_refs if r.record_id in shown_ids],
            list_records=record_refs,
            count=count,
            time_stable=stable,
        )
