"""End-to-end (real DB, FakeBackend): facts are stored as facts, not as open
tasks, and plain possession/birthday statements reach the store path even when
the model router misfiles them."""
import datetime as dt

from tests.conftest import requires_db
from io_assistant.db import models as m
from io_assistant.models_domain import (
    ExtractedItem,
    ExtractedOccasion,
    ExtractedPerson,
    ExtractedPlace,
    ExtractedRecord,
    ExtractionResult,
    Plan,
    Step,
)
from io_assistant.orchestrator import Orchestrator
from tests.test_orchestrator_store import _stub_embedder

NOW = dt.datetime(2026, 12, 14, 15, 0, tzinfo=dt.timezone.utc)


def _orch(config, db, fake_backend, monkeypatch):
    _stub_embedder(monkeypatch)
    return Orchestrator(config, session_factory=lambda: db, backend=fake_backend)


@requires_db
def test_hobby_fact_is_not_filed_as_a_task(db, config, fake_backend, monkeypatch):
    fake_backend.set_intent("store")
    fake_backend.set_extraction(ExtractionResult(
        people=[ExtractedPerson(name="Sam", confidence=0.9)],
        records=[ExtractedRecord(kind="task", title="play guitar", status="open",
                                 due_phrase="today", people=["Sam"], confidence=0.9)]))
    res = _orch(config, db, fake_backend, monkeypatch).handle(
        "Sam is on my team; he plays guitar", captured_at=NOW)
    assert res.intent == "store" and res.stored and res.stored.record_ids
    rec = db.get(m.Record, res.stored.record_ids[0])
    assert rec.kind == "note"
    assert rec.status is None and rec.due_at is None


@requires_db
def test_lent_item_is_an_event(db, config, fake_backend, monkeypatch):
    fake_backend.set_intent("store")
    fake_backend.set_extraction(ExtractionResult(
        people=[ExtractedPerson(name="Sam", confidence=0.9)],
        items=[ExtractedItem(name="camera", confidence=0.9)],
        records=[ExtractedRecord(kind="task", title="lend camera to Sam", status="open",
                                 people=["Sam"], items=["camera"], confidence=0.9)]))
    res = _orch(config, db, fake_backend, monkeypatch).handle(
        "I lent my camera to Sam", captured_at=NOW)
    rec = db.get(m.Record, res.stored.record_ids[0])
    assert rec.kind == "event" and rec.status is None and rec.due_at is None


@requires_db
def test_true_task_still_defaults_to_due_today(db, config, fake_backend, monkeypatch):
    fake_backend.set_intent("store")
    fake_backend.set_extraction(ExtractionResult(records=[
        ExtractedRecord(kind="task", title="call Ali", confidence=0.9)]))
    res = _orch(config, db, fake_backend, monkeypatch).handle(
        "I need to call Ali", captured_at=NOW)
    rec = db.get(m.Record, res.stored.record_ids[0])
    assert rec.kind == "task" and rec.status == "open" and rec.due_at is not None


@requires_db
def test_possession_statement_routes_to_store_not_files(db, config, fake_backend,
                                                        monkeypatch):
    fake_backend.set_intent("file")      # what the model router answered
    fake_backend.set_extraction(ExtractionResult(
        items=[ExtractedItem(name="passport", confidence=0.9)],
        places=[ExtractedPlace(name="top drawer", confidence=0.8)],
        records=[ExtractedRecord(kind="note", title="passport is in the top drawer",
                                 items=["passport"], places=["top drawer"],
                                 confidence=0.9)]))
    res = _orch(config, db, fake_backend, monkeypatch).handle(
        "My passport is in the top drawer", captured_at=NOW)
    assert "route" not in fake_backend.calls
    assert res.intent == "store" and res.stored and res.stored.record_ids
    assert db.query(m.Item).filter(m.Item.name == "passport").count() == 1
    assert db.query(m.Place).filter(m.Place.name == "top drawer").count() == 1


@requires_db
def test_birthday_statement_routes_to_store(db, config, fake_backend, monkeypatch):
    fake_backend.set_intent("unknown")
    fake_backend.set_extraction(ExtractionResult(
        people=[ExtractedPerson(name="Maya", confidence=0.9)],
        occasions=[ExtractedOccasion(name="Maya's birthday", date_phrase="March 3rd",
                                     confidence=0.9)],
        records=[ExtractedRecord(kind="note", title="Maya's birthday is March 3rd",
                                 people=["Maya"], occasions=["Maya's birthday"],
                                 confidence=0.9)]))
    res = _orch(config, db, fake_backend, monkeypatch).handle(
        "Maya's birthday is March 3rd", captured_at=NOW)
    assert "route" not in fake_backend.calls
    assert res.intent == "store"
    occ = db.query(m.Occasion).filter(m.Occasion.name == "Maya's birthday").one()
    assert (occ.date.month, occ.date.day) == (3, 3)
    assert "Nothing" not in res.message


@requires_db
def test_combined_mode_store_steps_are_validated_too(db, config, fake_backend,
                                                     monkeypatch):
    config.backend.provider = "anthropic"          # auto -> combined
    fake_backend.set_decide(Plan(steps=[Step(kind="store", extraction=ExtractionResult(
        records=[ExtractedRecord(kind="task", title="works at the library",
                                 status="open", confidence=0.9)]))]))
    res = _orch(config, db, fake_backend, monkeypatch).handle(
        "Maya works at the library", captured_at=NOW)
    rec = db.get(m.Record, res.stored.record_ids[0])
    assert rec.status is None and rec.due_at is None
