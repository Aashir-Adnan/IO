"""Response caches: a repeated or trivial turn must not cost a model call.

Three small in-memory LRUs, one `Caches` per Orchestrator (a config change
builds a new one, which is the "cleared when prompt/model/config changes" rule):

* route   - normalized utterance (+ context hash, model, prompt) -> intent.
            Pure function of its key; nothing to invalidate but the key itself.
* embed   - exact text (+ embedder source and model) -> vector. Deterministic.
* answer  - read-only memory answers (QueryPipeline.answer). Keyed by the data
            version, the local date, the conversation context and the question;
            bumped by ANY write, so a stale answer is unreachable (see below).

Data version: a process-wide counter bumped when a session flushes a change to a
memory table, again when that session commits or rolls back (another session
can have read the in-between state), and on ORM bulk statements. A cheap
(count, max(updated_at)) fingerprint of the memory tables rides in the key so a
write by another process or by raw SQL still invalidates.

Never cached: clock / date / weather / web / mail / file questions (CLOCKISH),
"again / refresh / re-check" (BYPASS), follow-ups that lean on the conversation
(FOLLOWUP, only when there is one), and answers that mention anything dated
today or recurring (their wording changes within the day) — see `time_stable`.
"""
from __future__ import annotations

import hashlib
import re
import threading
from collections import OrderedDict
from itertools import chain

from sqlalchemy import event, text
from sqlalchemy.orm import Session

__all__ = ["LRU", "Caches", "norm", "bypass", "answer_key", "time_stable",
           "version", "install_write_listeners"]


class LRU:
    """Bounded, thread-safe; size 0 stores nothing (the cache is off)."""

    def __init__(self, size: int):
        self.size = max(0, int(size))
        self._d: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self.hits = self.misses = 0

    def get(self, key):
        if not self.size:
            return None
        with self._lock:
            if key in self._d:
                self._d.move_to_end(key)
                self.hits += 1
                return self._d[key]
            self.misses += 1
            return None

    def put(self, key, value) -> None:
        if not self.size:
            return
        with self._lock:
            self._d[key] = value
            self._d.move_to_end(key)
            while len(self._d) > self.size:
                self._d.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._d.clear()

    def stats(self) -> dict:
        n = self.hits + self.misses
        return {"size": len(self._d), "max": self.size, "hits": self.hits,
                "misses": self.misses, "hit_rate": round(self.hits / n, 3) if n else 0.0}


class Caches:
    def __init__(self, cfg=None):
        on = cfg is None or cfg.enabled
        g = lambda name, d: getattr(cfg, name, d) if on else 0  # noqa: E731
        self.enabled = bool(on)
        self.route = LRU(g("route_size", 256))
        self.embed = LRU(g("embed_size", 512))
        self.answer = LRU(g("answer_size", 64))
        if self.enabled:
            install_write_listeners()

    def clear(self) -> None:
        for c in (self.route, self.embed, self.answer):
            c.clear()

    def stats(self) -> dict:
        return {"enabled": self.enabled, "data_version": version.value,
                "route": self.route.stats(), "embed": self.embed.stats(),
                "answer": self.answer.stats()}


def norm(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").strip().lower()).strip(" .,!?;:")


def digest(*parts) -> str:
    return hashlib.sha1("\x1f".join(str(p) for p in parts).encode()).hexdigest()[:16]


BYPASS = re.compile(r"\b(?:again|refresh|re-?check|re-?run|re-?do|once more|try again)\b", re.I)
# anything whose true answer moves with the clock or lives outside memory
CLOCKISH = re.compile(
    r"\b(?:now|right now|currently|current|at the moment|tonight|this (?:morning|afternoon|evening)|"
    r"in (?:an?|\d+|the next|a few) (?:hours?|minutes?|mins?)|next (?:hour|few minutes)|soon|later today|"
    r"time|clock|date|day is it|weather|temperature|forecast|news|latest|"
    r"e-?mails?|inbox|gmail|drive|files?|folders?|downloads?|documents?|web|google|search|online)\b", re.I)
FOLLOWUP = re.compile(r"^\W*(?:and|also|plus|then|what about|how about|ok(?:ay)?|so)\b|"
                      r"\b(?:it|that|they|them|those|these|there|he|she|him|her|his|hers|same|"
                      r"other|another|too)\b", re.I)


def bypass(question: str) -> bool:
    return bool(BYPASS.search(question or ""))


def answer_key(question: str, context: str | None, now, fingerprint, salt: str):
    """The answer-cache key, or None when this question must not be cached."""
    q = norm(question)
    if not q or bypass(q) or CLOCKISH.search(q):
        return None
    ctx = (context or "").strip()
    if ctx and (FOLLOWUP.search(q) or len(q.split()) <= 3):
        return None                       # leans on the conversation: never
    return (q, digest(ctx), now.date().isoformat(), version.value, fingerprint, salt)


def time_stable(rows, now) -> bool:
    """False when the answer's wording can change within the day: a row dated
    today (becomes overdue / past as the hours go by) or a recurring one."""
    today = now.date()
    for r in rows:
        o = getattr(r, "obj", r)
        if getattr(o, "recurrence_rule", None):
            return False
        for col in ("due_at", "occurred_at", "ends_at"):
            d = getattr(o, col, None)
            if d is not None and (d.astimezone(now.tzinfo) if now.tzinfo else d).date() == today:
                return False
    return True


_FP = text("select "
           + ", ".join(f"(select count(*) from {t}), (select coalesce(max(updated_at)::text, '') from {t})"
                       for t in ("records", "people", "places", "items", "occasions", "collections")))


def fingerprint(session) -> tuple:
    session.flush()                       # a pending write bumps the version before the key is read
    return tuple(session.execute(_FP).one())


class _Version:
    def __init__(self):
        self.value = 0
        self._lock = threading.Lock()

    def bump(self) -> None:
        with self._lock:
            self.value += 1


version = _Version()
_installed = False


def install_write_listeners() -> None:
    """Bump `version` on every memory write (idempotent, process-wide)."""
    global _installed
    if _installed:
        return
    _installed = True
    from io_assistant.db import models as m
    content = (m.Record, m.Person, m.Place, m.Item, m.Occasion, m.Collection, m.RecordPerson,
               m.RecordPlace, m.RecordItem, m.RecordOccasion, m.OccasionPerson)

    @event.listens_for(Session, "after_flush")
    def _flush(session, _ctx):
        if any(isinstance(o, content) for o in chain(session.new, session.dirty, session.deleted)):
            session.info["io_cache_dirty"] = True
            version.bump()

    def _settle(session, *_):
        if session.info.pop("io_cache_dirty", False):
            version.bump()                # visible to (or gone from) other sessions now

    event.listen(Session, "after_commit", _settle)
    event.listen(Session, "after_soft_rollback", _settle)

    @event.listens_for(Session, "do_orm_execute")
    def _bulk(state):
        if state.is_update or state.is_delete or state.is_insert:
            version.bump()
