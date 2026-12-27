"""A request to be reminded is a write, never a recall question (bug: "Can you
remind me to get toothpaste the next time I go for grocery?" answered "I don't
have anything on that yet", 1 RECALL · 0 WRITES)."""
import datetime as dt

import pytest
from sqlalchemy import select

from io_assistant.db import models as m
from io_assistant.models_domain import ExtractionResult
from io_assistant.orchestrator import Orchestrator
from io_assistant.query.memory_route import classify_memory_question
from io_assistant.route.reminder import is_reminder_request
from tests.conftest import StubEmbedder, requires_db

NOW = dt.datetime(2026, 12, 24, 12, 0, tzinfo=dt.timezone.utc)

REMINDERS = [
    "Can you remind me to get toothpaste the next time I go for grocery?",
    "Could you remind me to call mum tomorrow?",
    "Would you please remind me to pay the rent?",
    "Please remind me to water the plants",
    "Remind me to buy milk",
    "io, remind me to email Sara on Friday",
    "Don't let me forget to renew my passport",
    "Don't forget to pick up the parcel",
    "Remember to take my pills tonight",
    "Next time I go to the pharmacy I need to get vitamins",
    "When I get to the office remind me to print the contract",
    "Whenever I see Tom, remind me to ask about the ladder",
    "Can you remind me when I get home to feed the cat?",
]
RECALL = [
    "What did I want to get at the grocery store?",
    "What did you remind me about yesterday?",
    "Did I ask you to remind me about the dentist?",
    "Remind me about Maya",
    "Remind me who Tom is",
    "When did I last go for grocery?",
    "Can you tell me about my dentist appointment?",
    "What was I supposed to buy next time I went shopping?",
]


@pytest.mark.parametrize("text", REMINDERS)
def test_reminder_phrasings_are_requests_not_recall(text):
    assert is_reminder_request(text)
    assert classify_memory_question(text, []) is None


@pytest.mark.parametrize("text", RECALL)
def test_recall_phrasings_are_not_reminder_requests(text):
    assert not is_reminder_request(text)


def _orch(config, fake_backend, db, monkeypatch, extraction=None):
    fake_backend.set_intent("query")        # the router would call it a question
    fake_backend.set_extraction(extraction or ExtractionResult())
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    o._embedder = StubEmbedder()
    return o


@requires_db
@pytest.mark.parametrize("text", [
    "Can you remind me to get toothpaste the next time I go for grocery?",
    "Remind me to get toothpaste the next time I go for grocery",
    "Please remind me to get toothpaste next time I go for grocery",
])
def test_pasted_bug_stores_an_open_task_with_the_trigger(config, fake_backend, db, monkeypatch, text):
    o = _orch(config, fake_backend, db, monkeypatch)
    res = o.handle(text, captured_at=NOW)
    assert res.intent == "store" and res.intent_kind == "ack"
    assert "remind you to get toothpaste" in res.message and "time you go for grocery" in res.message
    rec = db.execute(select(m.Record).where(m.Record.kind == "groceries")).scalars().one()
    assert rec.status == "open" and rec.due_at is None and rec.title == "toothpaste"
    assert "next time I go for grocery" in rec.attributes["trigger"]
    assert "route" not in fake_backend.calls and "phrase" not in fake_backend.calls


@requires_db
def test_shopping_item_goes_on_an_existing_grocery_list(config, fake_backend, db, monkeypatch):
    from io_assistant.collections.registry import upsert_collection
    from io_assistant.models_domain import ExtractedCollection
    upsert_collection(db, kind_slug="grocery_item", example_record_id=None, now=NOW,
                      proposal=ExtractedCollection(name="grocery list", checkable=True))
    o = _orch(config, fake_backend, db, monkeypatch)
    res = o.handle("Can you remind me to get toothpaste the next time I go for grocery?",
                   captured_at=NOW)
    assert "remind you to get toothpaste the next time you go for grocery" in res.message
    rec = db.execute(select(m.Record).where(m.Record.kind == "grocery_item")).scalars().one()
    assert rec.title == "toothpaste" and rec.status == "open"
    assert "next time I go for grocery" in (rec.body or "")


@requires_db
def test_real_recall_question_stays_recall(config, fake_backend, db, monkeypatch):
    o = _orch(config, fake_backend, db, monkeypatch)
    res = o.handle("What did I want to get at the grocery store?", captured_at=NOW)
    assert res.intent == "query"
    assert db.execute(select(m.Record)).first() is None


@requires_db
def test_compound_reminder_and_question_each_take_their_route(config, fake_backend, db, monkeypatch):
    o = _orch(config, fake_backend, db, monkeypatch)
    res = o.handle("Can you remind me to get toothpaste the next time I go for grocery?"
                   " Also what's on my list today?", captured_at=NOW)
    tasks = db.execute(select(m.Record).where(m.Record.status == "open")).scalars().all()
    assert len(tasks) == 1 and "toothpaste" in tasks[0].title
