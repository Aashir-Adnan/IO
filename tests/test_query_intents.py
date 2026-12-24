"""Common questions (tasks today/this week, what's on, birthdays coming up,
when did I last see X, how many tasks) are matched by keyword and answered by
deterministic SQL + templates: no route, no plan, no phrase call
(rules/llm-boundaries.md, deterministic first). Anything else falls through."""
import datetime as dt

import pytest

from tests.conftest import requires_db
from io_assistant.db import models as m
from io_assistant.orchestrator import Orchestrator
from io_assistant.query.intents import match_query_intent

TZ = dt.timezone.utc
NOW = dt.datetime(2026, 12, 13, 12, 0, tzinfo=TZ)        # a Sunday


@pytest.mark.parametrize("text,name,window", [
    ("what do I need to do today?", "tasks", "today"),
    ("What do I have to do this week", "tasks", "this week"),
    ("what's on my plate?", "tasks", None),
    ("my tasks", "tasks", None),
    ("anything due tomorrow?", "tasks", "tomorrow"),
    ("what's on this week?", "agenda", "this week"),
    ("what do I have on today?", "agenda", "today"),
    ("what's happening tomorrow", "agenda", "tomorrow"),
    ("any birthdays coming up?", "birthdays", None),
    ("upcoming birthdays", "birthdays", None),
    ("how many tasks do I have?", "count_tasks", None),
    ("how many open tasks are there", "count_tasks", None),
])
def test_matches(text, name, window):
    qi = match_query_intent(text)
    assert qi is not None and qi.name == name and qi.window == window


def test_last_seen_captures_the_name():
    qi = match_query_intent("when did I last see Ali?")
    assert qi.name == "last_seen" and qi.entity == "Ali"
    assert match_query_intent("When was the last time I saw Sara Khan").entity == "Sara Khan"


@pytest.mark.parametrize("text", [
    "what work do I have today?",
    "what did I do with Sara last month?",
    "what do I need to buy for the party?",
    "how many movies are on my watchlist?",
    "remind me what I need to do today and add milk",
    "what's the weather today?",
])
def test_falls_through(text):
    assert match_query_intent(text) is None


def _orch(db, config, fake_backend, monkeypatch):
    import io_assistant.orchestrator as o
    monkeypatch.setattr(o, "Embedder", lambda cfg: type("E", (), {
        "embed_one": lambda self, t: [0.0] * 768,
        "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})())
    return Orchestrator(config, session_factory=lambda: db, backend=fake_backend)


def _seed(db):
    u = m.Utterance(text="x", source="text", captured_at=NOW)
    db.add(u)
    db.flush()
    ali = m.Person(canonical_name="Ali", aliases=[])
    db.add(ali)
    db.flush()

    def rec(**kw):
        r = m.Record(attributes={}, source_utterance_id=u.id, **kw)
        db.add(r)
        db.flush()
        return r

    rec(kind="task", title="call the dentist", status="open",
        due_at=NOW + dt.timedelta(days=1))
    rec(kind="task", title="pay rent", status="open", due_at=NOW - dt.timedelta(days=2))
    rec(kind="task", title="renew passport", status="open",
        due_at=NOW + dt.timedelta(days=40))
    rec(kind="task", title="old thing", status="done", due_at=NOW)
    lunch = rec(kind="event", title="lunch with Ali", occurred_at=NOW - dt.timedelta(days=3))
    db.add(m.RecordPerson(record_id=lunch.id, person_id=ali.id))
    rec(kind="event", title="coffee with Ali", occurred_at=NOW - dt.timedelta(days=30))
    db.add(m.Occasion(name="Ali's birthday", date=dt.date(2026, 12, 20)))
    db.add(m.Occasion(name="Mum's birthday", date=dt.date(1965, 3, 2)))
    db.flush()


@requires_db
def test_tasks_today_template(db, config, fake_backend, monkeypatch):
    _seed(db)
    res = _orch(db, config, fake_backend, monkeypatch).handle(
        "what do I need to do today?", captured_at=NOW)
    assert fake_backend.calls == []
    assert res.intent == "query" and res.intent_kind == "answer"
    assert res.message == "1 thing for today:\n- pay rent (overdue, was due Fri 11 Dec)"
    assert db.query(m.Utterance).filter_by(resolved_intent="query").count() == 1


@requires_db
def test_tasks_this_week_and_open(db, config, fake_backend, monkeypatch):
    _seed(db)
    o = _orch(db, config, fake_backend, monkeypatch)
    week = o.handle("what do I have to do this week?", captured_at=NOW).message
    assert week.startswith("2 things for this week:")
    assert "- call the dentist (due tomorrow)" in week and "passport" not in week
    allopen = o.handle("my tasks", captured_at=NOW).message
    assert allopen.startswith("3 open:") and "renew passport" in allopen
    assert "old thing" not in allopen
    assert fake_backend.calls == []


@requires_db
def test_count_template(db, config, fake_backend, monkeypatch):
    _seed(db)
    res = _orch(db, config, fake_backend, monkeypatch).handle(
        "how many tasks do I have?", captured_at=NOW)
    assert res.message == "You have 3 open tasks."
    assert fake_backend.calls == []


@requires_db
def test_birthdays_use_the_next_anniversary(db, config, fake_backend, monkeypatch):
    _seed(db)
    res = _orch(db, config, fake_backend, monkeypatch).handle(
        "any birthdays coming up?", captured_at=NOW)
    assert res.message == "Coming up:\n- Ali's birthday, Sun 20 Dec"
    assert fake_backend.calls == []


@requires_db
def test_last_seen(db, config, fake_backend, monkeypatch):
    _seed(db)
    o = _orch(db, config, fake_backend, monkeypatch)
    assert o.handle("when did I last see Ali?", captured_at=NOW).message == \
        "You last saw Ali on Thu 10 Dec: lunch with Ali."
    assert o.handle("when did I last see Zed?", captured_at=NOW).message == \
        "I don't know anyone called Zed yet."
    assert fake_backend.calls == []


@requires_db
def test_agenda(db, config, fake_backend, monkeypatch):
    _seed(db)
    res = _orch(db, config, fake_backend, monkeypatch).handle(
        "what's on this week?", captured_at=NOW)
    assert fake_backend.calls == []
    assert "- call the dentist, due tomorrow" in res.message
    assert "pay rent" in res.message        # overdue surfaces too


@requires_db
def test_empty_answers(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch)
    assert o.handle("what do I need to do today?", captured_at=NOW).message == \
        "Nothing for today."
    assert o.handle("how many tasks do I have?", captured_at=NOW).message == \
        "You have no open tasks."
    assert o.handle("any birthdays coming up?", captured_at=NOW).message == \
        "No birthdays in the next 30 days."
    assert fake_backend.calls == []


import datetime as _dt
import pytest as _pytest


@_pytest.mark.parametrize("t,name,coll", [
    ("Read me my movie list", "list", "movie"), ("what's on my grocery list?", "list", "grocery"),
    ("show me the packing list", "list", "packing"), ("How many things are on my grocery list?", "count_list", "grocery"),
    ("how many items are on the gift list", "count_list", "gift"), ("what's on my list?", "tasks", None),
    ("now what's on my list", "tasks", None), ("What's in my packing list?", "list", "packing"),
])
def test_list_intents(t, name, coll):
    qi = match_query_intent(t)
    assert qi is not None and qi.name == name and qi.collection == coll, (t, qi)


@requires_db
def test_named_lists_resolve_by_synonym_and_count(db):
    from io_assistant.db import models as m
    from io_assistant.query.intents import answer_intent
    now = _dt.datetime(2026, 12, 24, 10, tzinfo=_dt.timezone.utc)
    u = m.Utterance(text="x", source="text", captured_at=now); db.add(u); db.flush()
    db.add(m.Collection(name="Movies to watch", kind_slug="to_watch", item_noun="movie", synonyms=["films"]))
    db.add(m.Collection(name="Books to read", kind_slug="to_read", item_noun="book", synonyms=[]))
    for k, t in [("to_watch", "Arrival"), ("to_watch", "Parasite"), ("to_read", "Dune"), ("grocery", "milk"),
                 ("grocery", "eggs"), ("grocery", "spinach")]:
        db.add(m.Record(kind=k, domain="home", title=t, status="open", source_utterance_id=u.id))
    db.flush()
    ans = answer_intent(db, match_query_intent("Read me my film list"), now)
    assert "Arrival" in ans.text and "Dune" not in ans.text
    ans = answer_intent(db, match_query_intent("How many things are on my shopping list?"), now)
    assert ans.text.startswith("3 items") and "milk" in ans.text
    assert answer_intent(db, match_query_intent("what's on my zanzibar list"), now) is None


@_pytest.mark.parametrize("t,name,ent", [
    ("Did I pay the council tax?", "did_i", "pay the council tax"), ("have I renewed the car insurance yet?", "did_i", "renewed the car insurance"),
    ("did I call the plumber already", "did_i", "call the plumber"), ("What did I spend on December 22nd?", "spent", "on December 22nd"),
    ("how much did I spend last week?", "spent", "last week"), ("did I say anything about the wifi?", None, None),
    ("when did I last see Dan?", "last_seen", "Dan"),
])
def test_status_and_spend_intents(t, name, ent):
    qi = match_query_intent(t)
    assert (qi.name if qi else None) == name and (qi.entity if qi else None) == ent, (t, qi)


@requires_db
def test_status_and_spend_answers(db):
    from io_assistant.db import models as m
    from io_assistant.query.intents import answer_intent
    from io_assistant.resolve.dates import local_tz
    now = _dt.datetime(2026, 12, 24, 10, tzinfo=local_tz())
    u = m.Utterance(text="x", source="text", captured_at=now); db.add(u); db.flush()
    for k, t, st, occ in [("task", "Pay council tax", "done", None), ("task", "Pay credit card bill", "open", None),
                          ("expense", "Spent 18 dollars on lunch with Dan on December 22", None, _dt.datetime(2026, 12, 22, 13, tzinfo=local_tz())),
                          ("expense", "Spent 62 dollars on groceries on December 20", None, _dt.datetime(2026, 12, 20, 12, tzinfo=local_tz()))]:
        db.add(m.Record(kind=k, domain="finance", title=t, status=st, occurred_at=occ, source_utterance_id=u.id))
    db.flush()
    assert answer_intent(db, match_query_intent("Did I pay the council tax?"), now).text.startswith("Yes")
    assert answer_intent(db, match_query_intent("did I pay the credit card bill yet?"), now).text.startswith("Not yet")
    assert answer_intent(db, match_query_intent("did I water the zanzibar plants?"), now) is None
    t = answer_intent(db, match_query_intent("What did I spend on December 22nd?"), now).text
    assert "18" in t and "62" not in t
    assert answer_intent(db, match_query_intent("what did I spend on groceries?"), now) is None
