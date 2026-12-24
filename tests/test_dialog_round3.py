"""Multi-turn carry-over without the model: ellipsis, a bare date after a store,
an answer to "which Dan?" by description, a question while a gate is open.
The DB is real; the fake model would store notes if reached."""
import datetime as dt

import pytest
from sqlalchemy import func, select

from io_assistant.db import models as m
from io_assistant.models_domain import ExtractedRecord, ExtractionResult
from io_assistant.orchestrator import Orchestrator
from io_assistant.resolve.dates import local_tz
from tests.conftest import requires_db

NOW = dt.datetime(2026, 12, 24, 10, 0, tzinfo=local_tz())
HIST = "user: earlier\nassistant: ok"


@pytest.fixture
def world(db, config, fake_backend, monkeypatch, stub_embedder):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: stub_embedder)
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    u = m.Utterance(text="seed", source="text", captured_at=NOW - dt.timedelta(hours=3), resolved_intent="store")
    db.add(u)
    db.flush()
    for name, notes in [("Dan Okafor", "college friend, lives in Leeds"), ("Dan Reyes", "coworker, handles the Q1 budget")]:
        db.add(m.Person(canonical_name=name, aliases=[], notes=notes))
    db.add(m.Record(kind="task", domain="home", title="Call the plumber", status="open", source_utterance_id=u.id))
    db.flush()
    return o, fake_backend, db


def _records(db):
    return db.scalar(select(func.count()).select_from(m.Record))


def _say(o, text, **kw):
    return o.handle(text, captured_at=NOW, history=HIST, **kw)


@requires_db
@pytest.mark.parametrize("answer,name", [("the one from work", "Dan Reyes"), ("the college friend", "Dan Okafor"),
                                         ("Okafor", "Dan Okafor"), ("the coworker", "Dan Reyes"),
                                         ("the guy who handles the budget", "Dan Reyes")])
def test_which_dan_by_description(world, answer, name):
    o, fb, db = world
    first = _say(o, "Remind me to email Dan on Monday")
    assert first.ask is not None
    fb.set_extraction(ExtractionResult(records=[ExtractedRecord(kind="task", title=f"email {name}",
                                                                when_phrase="on Monday", confidence=0.9)]))
    res = _say(o, answer, ask=first.ask)
    assert res.decision == f"Dan -> {name}", res.message


@requires_db
@pytest.mark.parametrize("follow,day", [("on the 28th", 28), ("no wait, the 30th", 30), ("oops, Tuesday", 29),
                                        ("sorry, I meant Monday", 28)])
def test_bare_date_after_a_store_moves_it(world, follow, day):
    o, fb, db = world
    fb.set_extraction(ExtractionResult(records=[ExtractedRecord(kind="task", title="order flowers for Mom", confidence=0.9)]))
    _say(o, "Remind me to order flowers for Mom")
    n = _records(db)
    res = _say(o, follow)
    rec = db.execute(select(m.Record).where(m.Record.title == "order flowers for Mom")).scalar_one()
    assert _records(db) == n and rec.due_at.astimezone(local_tz()).day == day, res.message


@requires_db
def test_bare_day_keeps_the_occasion_month(world):
    o, fb, db = world
    u = m.Utterance(text="Dan's birthday is on the 3rd of March", source="text", captured_at=NOW, resolved_intent="store")
    db.add(u)
    db.flush()
    r = m.Record(kind="note", domain="social", title="Dan's birthday is on the 3rd of March", source_utterance_id=u.id)
    occ = m.Occasion(name="Dan's birthday", date=dt.date(2027, 3, 3))
    db.add_all([r, occ])
    db.flush()
    db.add(m.RecordOccasion(record_id=r.id, occasion_id=occ.id))
    db.flush()
    res = _say(o, "no wait, the 8th")
    assert occ.date == dt.date(2027, 3, 8), res.message


@requires_db
def test_ellipsis_rebuilds_the_question(world):
    o, fb, db = world
    fb.set_answer("The ladder is under the bed.")
    db.add(m.Utterance(text="Where's the tent?", source="text", captured_at=NOW, resolved_intent="query"))
    db.flush()
    seen = []
    orig = o._handle_fresh

    def spy(session, text, **kw):
        seen.append(text)
        return orig(session, text, **kw)
    o._handle_fresh = spy
    _say(o, "and the ladder?")
    assert "Where's the ladder?" in seen


@requires_db
def test_question_during_a_gate_is_answered_not_saved(world):
    from io_assistant.orchestrator import PendingComplete
    o, fb, db = world
    rec = db.execute(select(m.Record).where(m.Record.title == "Call the plumber")).scalar_one()
    gate = PendingComplete(candidate_ids=[rec.id], target_status="done")
    n = _records(db)
    res = _say(o, "what's left on my list?", pending=gate)
    assert _records(db) == n and res.intent_kind != "gate" and rec.status == "open"
    res = _say(o, "the plumber one", pending=gate)
    db.expire_all()
    assert db.get(m.Record, rec.id).status == "done", res.message


@requires_db
@pytest.mark.parametrize("t", ["ok, follow the instruction in them", "Don't forget, no wait, forget it, don't remind me",
                               "Add a birthday", "Put it on Friday"])
def test_nothing_is_stored(world, t):
    o, fb, db = world
    fb.set_extraction(ExtractionResult(records=[ExtractedRecord(kind="note", title=t, confidence=0.9)]))
    n = _records(db)
    o.handle(t, captured_at=NOW)
    assert _records(db) == n


@requires_db
@pytest.mark.parametrize("answer", ["Ilse, May 30", "it's Ilse's, on the 30th of May", "Ilse - 30/5"])
def test_empty_noun_question_takes_the_answer(world, answer):
    o, fb, db = world
    first = o.handle("Add a birthday", captured_at=NOW)
    assert first.ask is not None and first.ask.handler == "fill"
    seen = []
    orig = o._handle_fresh

    def spy(session, text, **kw):
        seen.append(text)
        return orig(session, text, **kw)
    o._handle_fresh = spy
    o.handle(answer, captured_at=NOW, ask=first.ask)
    assert seen and seen[0] == f"Add a birthday: {answer}"


@requires_db
def test_empty_noun_question_dropped_by_a_new_request(world):
    o, fb, db = world
    first = o.handle("Add a birthday", captured_at=NOW)
    seen = []
    orig = o._handle_fresh

    def spy(session, text, **kw):
        seen.append(text)
        return orig(session, text, **kw)
    o._handle_fresh = spy
    o.handle("what's on tomorrow?", captured_at=NOW, ask=first.ask)
    assert seen and seen[0] == "what's on tomorrow?"
