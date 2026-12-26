"""Live bug 2026-12-24: "I'm running over to a niece for dinner with the family.
Okay?" went to recall, got improvised advice and a '1 MEMORY USED' card.
A plan is stored; a recall that found nothing says so (no advice, no card) and
offers to save a first-person statement; a statement's clause is no lookup."""
import datetime as dt

import pytest
from sqlalchemy import func, select

from io_assistant.db import models as m
from io_assistant.models_domain import ExtractedRecord, ExtractionResult, Plan, Step
from io_assistant.orchestrator import Orchestrator
from io_assistant.resolve.dates import local_tz
from tests.conftest import requires_db

NOW = dt.datetime(2026, 12, 24, 10, 0, tzinfo=local_tz())
_ADVICE = "I don't have information about your schedule. Make sure to let someone know you're leaving."


@pytest.fixture
def world(db, config, fake_backend, monkeypatch, stub_embedder):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: stub_embedder)
    fake_backend.set_intent("query")                     # the router's mistake
    fake_backend.set_plan({"subqueries": [{"target_type": "record"}], "answer_shape": "text"})
    fake_backend.set_answer(_ADVICE)
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    o._embedder = stub_embedder
    return o, fake_backend, db


def _n(db):
    return db.scalar(select(func.count()).select_from(m.Record))


def _seed_note(db, title="Dan likes jazz"):
    u = m.Utterance(text=title, source="text", captured_at=NOW)
    db.add(u)
    db.flush()
    db.add(m.Record(kind="note", domain="other", title=title, attributes={}, source_utterance_id=u.id))
    db.flush()


def _event(title):
    return ExtractionResult(records=[ExtractedRecord(kind="event", title=title, confidence=0.9)])


@requires_db
@pytest.mark.parametrize("text", [
    "I'm running over to a niece for dinner with the family. Okay?",
    "im running over to Priya's for dinner with the family okay",
    "We're having lunch at noon with Sam, right?",
    "Off to the dentist",
    "I'll be at the gym till 6",
])
def test_a_plan_is_stored_not_recalled(world, text):
    o, be, db = world
    be.set_extraction(_event("dinner with the family"))
    res = o.handle(text, captured_at=NOW)
    assert res.intent == "store" and _n(db) == 1
    assert "phrase" not in be.calls and "route" not in be.calls


@requires_db
def test_a_question_with_irrelevant_rows_says_nothing_and_uses_no_memory(world):
    o, be, db = world
    _seed_note(db)
    res = o.handle("What time is my dinner?", captured_at=NOW)
    assert "phrase" in be.calls
    assert res.message == "I don't have anything on that yet."
    assert not any(c.type == "sources" for c in res.cards) and res.ask is None


@requires_db
def test_a_statement_memory_has_nothing_for_gets_a_save_offer(world):
    o, be, db = world
    _seed_note(db)
    text = "My sister reckons the new cafe is overpriced"
    res = o.handle(text, captured_at=NOW)
    assert res.message == "I don't have anything on that yet. Want me to save it?"
    assert res.ask is not None and not res.cards and _n(db) == 1
    be.set_extraction(ExtractionResult(records=[ExtractedRecord(
        kind="note", title="sister reckons the new cafe is overpriced", confidence=0.9)]))
    yes = o.handle("yes", captured_at=NOW, ask=res.ask)
    assert yes.intent == "store" and _n(db) == 2


@requires_db
def test_the_save_offer_takes_no(world):
    o, be, db = world
    res = o.handle("My sister reckons the new cafe is overpriced", captured_at=NOW)
    no = o.handle("no", captured_at=NOW, ask=res.ask)
    assert no.message == "Okay." and _n(db) == 0


@requires_db
def test_a_real_answer_keeps_its_card_and_loses_only_advice(world):
    o, be, db = world
    _seed_note(db)
    be.set_answer("Dan likes jazz. Make sure to get him a record!")
    res = o.handle("What does Dan like?", captured_at=NOW)
    assert res.message == "Dan likes jazz. Make sure to get him a record!"
    assert any(c.type == "sources" for c in res.cards)


@requires_db
def test_a_statement_clause_is_not_a_lookup(world, config):
    _, be, db = world
    config.backend.decide = "combined"
    o = Orchestrator(config, session_factory=lambda: db, backend=be)
    be.set_decide(Plan(steps=[Step(kind="store", extraction=ExtractionResult(records=[ExtractedRecord(
        kind="note", title="watched Past Lives", confidence=0.9)])),
        Step(kind="query", question="loved it")]))
    res = o.handle("I watched Past Lives last night, loved it", captured_at=NOW)
    assert res.intent == "store" and _n(db) == 1 and "phrase" not in be.calls


@requires_db
def test_a_real_ask_in_a_store_turn_still_runs(world, config):
    _, be, db = world
    config.backend.decide = "combined"
    o = Orchestrator(config, session_factory=lambda: db, backend=be)
    be.set_answer("You have milk.")
    be.set_decide(Plan(steps=[Step(kind="store", extraction=ExtractionResult(records=[ExtractedRecord(
        kind="note", title="the fridge is fixed", confidence=0.9)])),
        Step(kind="query", question="show me my list")]))
    o.handle("The fridge is fixed, show me my list", captured_at=NOW)
    assert "plan" in be.calls
