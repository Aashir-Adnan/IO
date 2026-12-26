"""Response caches (io_assistant/cache.py): hit, miss, invalidation on every kind
of write, the never-cache list, bypass phrases, and the stale-after-write test."""
import datetime as dt

import pytest
from sqlalchemy import update

from tests.conftest import requires_db
from io_assistant import cache as C
from io_assistant.config import CacheConfig
from io_assistant.db import models as m
from io_assistant.orchestrator import Orchestrator
from io_assistant.query.pipeline import QueryPipeline

NOW = dt.datetime(2026, 9, 8, 12, 0, tzinfo=dt.timezone.utc)
TOMORROW = NOW + dt.timedelta(days=1)


class _Emb:
    def embed_one(self, t):
        return [0.0] * 768

    def embed(self, ts):
        return [[0.0] * 768 for _ in ts]


# ------------------------------------------------------------------ units
def test_lru_bounded_and_counts():
    c = C.LRU(2)
    c.put("a", 1); c.put("b", 2); c.put("c", 3)
    assert c.get("a") is None and c.get("c") == 3 and c.get("b") == 2
    assert c.stats()["size"] == 2 and c.hits == 2 and c.misses == 1


def test_lru_size_zero_is_off():
    c = C.LRU(0)
    c.put("a", 1)
    assert c.get("a") is None and c.misses == 0


def test_caches_disabled_by_config():
    cs = C.Caches(CacheConfig(enabled=False))
    cs.route.put("k", "query")
    assert cs.route.get("k") is None and cs.stats()["enabled"] is False


@pytest.mark.parametrize("a,b", [("What's on today?", "  what's  on TODAY "), ("Hi!", "hi")])
def test_norm(a, b):
    assert C.norm(a) == C.norm(b)


@pytest.mark.parametrize("q", [
    "what time is it", "what's the date", "what day is it", "what's the weather like",
    "any new emails from Dan", "what's in my downloads folder", "search the web for pandas",
    "what is happening right now", "what's on tonight", "anything due in an hour",
    "what's the latest on the house", "what's due soon",
])
def test_never_cached_questions(q):
    assert C.answer_key(q, None, NOW, (), "s") is None


@pytest.mark.parametrize("q", ["what's on my list again", "refresh my tasks", "re-check my list",
                               "recheck my reminders", "try again", "run that once more"])
def test_bypass_phrases(q):
    assert C.bypass(q) and C.answer_key(q, None, NOW, (), "s") is None


@pytest.mark.parametrize("q", ["and tomorrow?", "what about Dan", "what's his number",
                               "and the ladder", "how many", "same for Friday"])
def test_followups_with_context_never_cached(q):
    assert C.answer_key(q, "User: x\nIO: y", NOW, (), "s") is None


def test_same_question_in_a_new_chat_is_cacheable():
    k = C.answer_key("Who is Priya?", None, NOW, (), "s")
    assert k is not None and k == C.answer_key("  who is priya", "", NOW, (), "s")
    assert k != C.answer_key("who is priya", "User: other\nIO: chat", NOW, (), "s")   # no leak across chats
    assert k != C.answer_key("who is priya", None, TOMORROW, (), "s")                # date change
    assert k != C.answer_key("who is priya", None, NOW, (), "other-model")


class _Row:
    def __init__(self, **kw):
        self.obj = type("O", (), {"recurrence_rule": None, "due_at": None, "occurred_at": None,
                                  "ends_at": None, **kw})()


@pytest.mark.parametrize("kw,stable", [
    ({}, True),
    ({"due_at": NOW + dt.timedelta(days=3)}, True),
    ({"occurred_at": NOW - dt.timedelta(days=3)}, True),
    ({"due_at": NOW + dt.timedelta(hours=2)}, False),        # dated today: overdue later
    ({"occurred_at": NOW - dt.timedelta(hours=2)}, False),
    ({"recurrence_rule": "FREQ=DAILY"}, False),
])
def test_time_stable(kw, stable):
    assert C.time_stable([_Row(**kw)], NOW) is stable


# ------------------------------------------------------------ write listeners
def _add_utt(db):
    u = m.Utterance(text="x", source="text", captured_at=NOW)
    db.add(u); db.flush()
    return u


def _record(db, title="dentist on friday"):
    u = _add_utt(db)
    r = m.Record(kind="event", domain="other", title=title, attributes={}, source_utterance_id=u.id)
    db.add(r); db.flush()
    return r


def _w_record(db): _record(db)
def _w_person(db): db.add(m.Person(canonical_name="Dan", aliases=[])); db.flush()
def _w_place(db): db.add(m.Place(name="Gym", aliases=[])); db.flush()
def _w_item(db): db.add(m.Item(name="Passport", aliases=[])); db.flush()
def _w_occasion(db): db.add(m.Occasion(name="Eid")); db.flush()
def _w_update(db): _record(db).title = "changed"; db.flush()
def _w_delete(db): db.delete(_record(db)); db.flush()
def _w_link(db):
    r = _record(db); p = m.Person(canonical_name="Sam", aliases=[]); db.add(p); db.flush()
    db.add(m.RecordPerson(record_id=r.id, person_id=p.id)); db.flush()
def _w_bulk(db):
    r = _record(db)
    db.execute(update(m.Record).where(m.Record.id == r.id).values(title="bulk"))
def _w_alias(db):
    p = m.Person(canonical_name="Ali", aliases=[]); db.add(p); db.flush()
    p.aliases = ["Alee"]; db.flush()


@requires_db
@pytest.mark.parametrize("write", [_w_record, _w_person, _w_place, _w_item, _w_occasion, _w_update,
                                   _w_delete, _w_link, _w_bulk, _w_alias])
def test_every_write_bumps_the_data_version(db, write):
    C.install_write_listeners()
    before = C.version.value
    write(db)
    assert C.version.value > before


@requires_db
def test_utterance_log_does_not_invalidate(db):
    C.install_write_listeners()
    before = C.version.value
    _add_utt(db)
    assert C.version.value == before


@requires_db
def test_fingerprint_select_does_not_bump(db):
    C.install_write_listeners()
    before = C.version.value
    C.fingerprint(db); C.fingerprint(db)
    assert C.version.value == before


@requires_db
def test_rollback_after_a_write_bumps(db):
    C.install_write_listeners()
    sp = db.begin_nested()
    _w_record(db)
    mid = C.version.value
    sp.rollback()                      # another session may have read the in-between state
    assert C.version.value > mid


# ------------------------------------------------------------- route + embed
class _Backend:
    _model = "m1"

    def __init__(self, intent="query"):
        self.intent, self.n = intent, 0

    def route(self, u, *, context=None):
        self.n += 1
        return self.intent


def test_route_cache_hit_context_and_unknown():
    from io_assistant.route.router import Router
    cs = C.Caches(CacheConfig()); b = _Backend()
    r = Router(b, cs.route)
    assert r.classify("What's on today?") == "query"
    assert r.classify("  what's on TODAY ") == "query" and b.n == 1
    r.classify("what's on today", context="other chat"); assert b.n == 2   # context is part of the key
    u = _Backend("unknown"); ru = Router(u, cs.route)
    ru.classify("blah"); ru.classify("blah"); assert u.n == 2              # unknown is never kept
    b2 = _Backend(); b2._model = "m2"
    Router(b2, cs.route).classify("what's on today"); assert b2.n == 1     # another model: its own entries
    off = _Backend(); ro = Router(off, C.Caches(CacheConfig(enabled=False)).route)
    ro.classify("x"); ro.classify("x"); assert off.n == 2


def test_embed_cache_batches_and_copies(config):
    from io_assistant.backend.embed import Embedder
    e = Embedder(config)
    seen = []
    e._embed_ollama_raw = lambda ts: (seen.append(list(ts)), [[float(len(t))] * 768 for t in ts])[1]
    e._mode = "ollama"
    e.use_cache(C.LRU(8))
    assert e.embed(["a", "bb"])[1][0] == 2.0
    v = e.embed(["bb", "ccc"])
    assert seen == [["a", "bb"], ["ccc"]] and v[1][0] == 3.0
    v[0][0] = 99.0                                   # a caller mutating its copy...
    assert e.embed(["bb"])[0][0] == 2.0              # ...cannot poison the cache
    e2 = Embedder(config); e2._embed_ollama_raw = e._embed_ollama_raw; e2._mode = "ollama"
    e2.embed(["bb"]); e2.embed(["bb"])
    assert seen[-1] == ["bb"] and seen.count(["bb"]) == 2    # no cache attached: always computes


# ------------------------------------------------------------ answer cache
PLAN = {"subqueries": [{"target_type": "record", "kind_filter": ["event"]}], "answer_shape": "text"}


def _pipe(db, config, fake_backend, **kw):
    cs = C.Caches(config.cache.model_copy(update={"enabled": True, **kw}))
    fake_backend.set_plan(PLAN)
    fake_backend.set_answer("You have a dentist on friday.")
    return QueryPipeline(fake_backend, _Emb(), config.resolver, cache=cs), cs


def _n(fb, what): return fb.calls.count(what)


@requires_db
def test_repeat_is_served_from_cache(db, config, fake_backend):
    _record(db)
    pipe, cs = _pipe(db, config, fake_backend)
    a = pipe.answer(db, "what events do I have?", NOW)
    b = pipe.answer(db, "What events do I have", NOW)
    assert (a.cached, b.cached) == (False, True) and a.text == b.text
    assert _n(fake_backend, "plan") == 1 and _n(fake_backend, "phrase") == 1
    assert b.n_rows == a.n_rows and b.source_record_ids == a.source_record_ids
    assert cs.stats()["answer"]["hits"] == 1
    b.text = "mutated"                                       # a caller cannot poison the entry
    assert pipe.answer(db, "what events do I have?", NOW).text == a.text


@requires_db
@pytest.mark.parametrize("write", [_w_record, _w_person, _w_place, _w_item, _w_occasion, _w_update,
                                   _w_delete, _w_link, _w_bulk, _w_alias])
def test_every_write_invalidates_the_answer(db, config, fake_backend, write):
    _record(db)
    pipe, _ = _pipe(db, config, fake_backend)
    pipe.answer(db, "what events do I have?", NOW)
    assert pipe.answer(db, "what events do I have?", NOW).cached
    write(db)
    after = pipe.answer(db, "what events do I have?", NOW)
    assert not after.cached and _n(fake_backend, "phrase") == 2


@requires_db
def test_stale_after_write_gives_the_new_answer(db, config, fake_backend):
    """store a fact, ask, store a correcting fact, ask again -> the new answer."""
    pipe, _ = _pipe(db, config, fake_backend)
    pipe_orch_rows = _record(db, "my fiancee is Sana")
    fake_backend.set_answer("Your fiancee is Sana.")
    assert pipe.answer(db, "who is my fiancee?", NOW).text == "Your fiancee is Sana."
    assert pipe.answer(db, "who is my fiancee?", NOW).cached
    pipe_orch_rows.title = "my fiancee is Zara (not Sana)"
    db.flush()
    fake_backend.set_answer("Your fiancee is Zara.")
    again = pipe.answer(db, "who is my fiancee?", NOW)
    assert again.text == "Your fiancee is Zara." and not again.cached


@requires_db
def test_another_process_write_changes_the_fingerprint(db, config, fake_backend):
    from sqlalchemy import text
    _record(db)
    pipe, _ = _pipe(db, config, fake_backend)
    pipe.answer(db, "what events do I have?", NOW)
    db.execute(text("update records set updated_at = now() + interval '1 second'"))   # raw SQL, no ORM event
    assert not pipe.answer(db, "what events do I have?", NOW).cached


@requires_db
def test_date_change_misses(db, config, fake_backend):
    _record(db)
    pipe, _ = _pipe(db, config, fake_backend)
    pipe.answer(db, "what events do I have?", NOW)
    assert not pipe.answer(db, "what events do I have?", TOMORROW).cached


@requires_db
@pytest.mark.parametrize("q", ["what time is it", "any emails from Dan?", "what's the weather",
                               "what events do I have again", "refresh my events", "what's due soon"])
def test_never_cache_list_and_bypass_always_call_the_model(db, config, fake_backend, q):
    _record(db)
    pipe, _ = _pipe(db, config, fake_backend)
    pipe.answer(db, q, NOW); pipe.answer(db, q, NOW)
    assert _n(fake_backend, "phrase") == 2


@requires_db
def test_conversation_context_is_part_of_the_key(db, config, fake_backend):
    _record(db)
    pipe, _ = _pipe(db, config, fake_backend)
    q = "what events do I have this week"
    pipe.answer(db, q, NOW, context="User: a\nIO: b")
    assert pipe.answer(db, q, NOW, context="User: a\nIO: b").cached
    assert not pipe.answer(db, q, NOW, context="User: other\nIO: chat").cached   # no leak across chats
    assert not pipe.answer(db, "and tomorrow?", NOW, context="User: a\nIO: b").cached
    assert not pipe.answer(db, "and tomorrow?", NOW, context="User: a\nIO: b").cached


@requires_db
def test_answers_worded_by_the_clock_are_not_cached(db, config, fake_backend):
    u = _add_utt(db)
    db.add(m.Record(kind="task", domain="other", title="call the bank", status="open", attributes={},
                    due_at=NOW + dt.timedelta(hours=3), source_utterance_id=u.id)); db.flush()
    pipe, _ = _pipe(db, config, fake_backend)
    fake_backend.set_plan({"subqueries": [{"target_type": "record", "kind_filter": ["task"],
                                           "status_filter": ["open"]}], "answer_shape": "text"})
    pipe.answer(db, "what tasks are open", NOW); pipe.answer(db, "what tasks are open", NOW)
    assert _n(fake_backend, "phrase") == 2


@requires_db
def test_errors_are_never_cached(db, config, fake_backend):
    _record(db)
    pipe, _ = _pipe(db, config, fake_backend)
    real = fake_backend.phrase
    fake_backend.phrase = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("model down"))
    with pytest.raises(RuntimeError):
        pipe.answer(db, "what events do I have?", NOW)
    fake_backend.phrase = real
    assert not pipe.answer(db, "what events do I have?", NOW).cached


@requires_db
def test_disabled_config_never_caches(db, config, fake_backend):
    _record(db)
    pipe, cs = _pipe(db, config, fake_backend, enabled=False)
    pipe.answer(db, "what events do I have?", NOW); pipe.answer(db, "what events do I have?", NOW)
    assert _n(fake_backend, "phrase") == 2 and cs.stats()["enabled"] is False


# ------------------------------------------------------------ end to end
def _orch(db, config, fake_backend, monkeypatch):
    import io_assistant.orchestrator as o
    stub = type("E", (), {"embed_one": lambda self, t: [0.0] * 768,
                          "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})
    monkeypatch.setattr(o, "Embedder", lambda cfg: stub())
    return Orchestrator(config.model_copy(update={"cache": CacheConfig()}),
                        session_factory=lambda: db, backend=fake_backend)


@requires_db
def test_orchestrator_flags_a_cached_reply_and_serves_it_instantly(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch)
    _record(db)
    fake_backend.set_intent("query"); fake_backend.set_plan(PLAN)
    fake_backend.set_answer("You have a dentist on friday.")
    o.handle("what events do I have today?", captured_at=NOW)   # the setup write settles on this turn's commit
    first = o.handle("what events do I have?", captured_at=NOW)
    second = o.handle("what events do I have?", captured_at=NOW)
    assert (first.cached, second.cached) == (False, True) and first.message == second.message
    assert o.cache.stats()["answer"]["hits"] >= 1
    n = _n(fake_backend, "phrase")
    o.handle("what events do I have, refresh", captured_at=NOW)
    assert _n(fake_backend, "phrase") == n + 1                # bypass phrase
