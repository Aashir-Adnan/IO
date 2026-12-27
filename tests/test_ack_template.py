"""Store acknowledgements are templates over what persist_store wrote —
no model call (rules/llm-boundaries.md, deterministic first)."""
import datetime as dt
import re

from tests.conftest import requires_db
from io_assistant.orchestrator import Orchestrator
from io_assistant.models_domain import (
    ExtractedCollection, ExtractedOccasion, ExtractedRecord, ExtractionResult)

NOW = dt.datetime(2026, 12, 13, 12, 0, tzinfo=dt.timezone.utc)


def _orch(db, config, fake_backend, monkeypatch, extraction):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: type("E", (), {
        "embed_one": lambda self, t: [0.0] * 768,
        "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})())
    fake_backend.set_intent("store")
    fake_backend.set_extraction(extraction)
    return Orchestrator(config, session_factory=lambda: db, backend=fake_backend)


def _stored(o, text, db):
    from sqlalchemy import select
    from io_assistant.db import models as m
    res = o.handle(text, captured_at=NOW)
    return res, db.execute(select(m.Record).order_by(m.Record.id)).scalars().all()


def _bodies(db, rec):
    """Every rotation of one record's clause (what the three wordings say)."""
    from io_assistant.extract.ack_template import _record_body
    return [_record_body(db, rec, NOW, k) for k in range(3)]


@requires_db
def test_task_ack_names_the_due_day(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="task", title="call the dentist", due_phrase="tomorrow",
                        status="open", confidence=0.9)]))
    res, (rec,) = _stored(o, "Remind me to call the dentist tomorrow", db)
    assert re.fullmatch(r"(?:Okay|Got it|Sure), I'll remind you to call the dentist tomorrow\.", res.message)
    assert "acknowledge" not in fake_backend.calls


@requires_db
def test_task_ack_wordings_and_a_non_verb_title(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="task", title="dentist appointment", due_phrase="tomorrow",
                        status="open", confidence=0.9)]))
    _, (rec,) = _stored(o, "dentist appointment tomorrow", db)
    assert _bodies(db, rec) == ["dentist appointment is down for tomorrow", "dentist appointment is tomorrow",
                                "I've got dentist appointment down for tomorrow"]   # "remind you to dentist" would be wrong


@requires_db
def test_task_without_a_date_never_invents_one(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="task", title="call the dentist", status="open", confidence=0.9)]))
    res, (rec,) = _stored(o, "I need to call the dentist", db)
    rec.due_at = None          # a bare task is stored due today; this is the record with no date at all
    assert _bodies(db, rec) == ["“call the dentist” is on your to-do list",
                                "I've added “call the dentist” to your to-do list",
                                "“call the dentist” is down on your to-do list"]


@requires_db
def test_overdue_task_is_not_promised_as_a_reminder(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="task", title="call the dentist", due_phrase="yesterday",
                        status="open", confidence=0.9)]))
    _, (rec,) = _stored(o, "call the dentist was due yesterday", db)
    rec.due_at, rec.occurred_at, rec.status = NOW - dt.timedelta(days=1), None, "open"
    assert _bodies(db, rec)[0] == "call the dentist is down as due yesterday"


@requires_db
def test_list_item_ack_names_the_list(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="shopping_item", title="milk", status="open",
                        collection=ExtractedCollection(name="shopping list",
                                                       checkable=True),
                        confidence=0.9)]))
    res, (rec,) = _stored(o, "Add milk to my shopping list", db)
    assert _bodies(db, rec) == ["I've added milk to your shopping list", "milk is on your shopping list now",
                                "I've put milk on your shopping list"]
    assert re.fullmatch(r"Added milk to your shopping list\.|(?:Okay|Got it|Sure), .*milk.*shopping list.*\.", res.message)
    assert "acknowledge" not in fake_backend.calls


def test_plain_list_sentence_is_the_short_form():
    from io_assistant.extract.ack_template import _sentence
    assert _sentence(["I've added milk to your shopping list"], 3) == "Added milk to your shopping list."
    assert _sentence(["I've added milk to your shopping list"], 0) == "Okay, I've added milk to your shopping list."


@requires_db
def test_occasion_only_ack(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(occasions=[
        ExtractedOccasion(name="Ali's birthday", date_phrase="December 20",
                          confidence=0.9)]))
    res = o.handle("Ali's birthday is on December 20", captured_at=NOW)
    assert re.fullmatch(r"(?:Okay|Got it|Sure), Ali's birthday is on Sun 20 Dec\.", res.message)
    assert "still open" not in res.message
    assert "acknowledge" not in fake_backend.calls


@requires_db
def test_plain_note_ack(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="fact", title="wifi password is on the fridge",
                        confidence=0.9)]))
    res, (rec,) = _stored(o, "the wifi password is on the fridge", db)
    assert _bodies(db, rec) == ["wifi password is on the fridge"] * 3
    assert re.fullmatch(r"(?:Okay|Got it|Sure), wifi password is on the fridge\.", res.message)


@requires_db
def test_event_ack_names_people_not_in_the_title_and_is_past_tense(db, config, fake_backend, monkeypatch):
    from io_assistant.models_domain import ExtractedPerson
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(
        people=[ExtractedPerson(name="Nadia", confidence=0.95)],
        records=[ExtractedRecord(kind="event", title="dinner", when_phrase="yesterday",
                                 people=["Nadia"], confidence=0.9)]))
    res, (rec,) = _stored(o, "had dinner with Nadia yesterday", db)
    assert _bodies(db, rec) == ["dinner with Nadia was yesterday"] * 3
    assert re.fullmatch(r"(?:Okay|Got it|Sure), dinner with Nadia was yesterday\.", res.message)


@requires_db
def test_future_event_wordings(db, config, fake_backend, monkeypatch):
    from io_assistant.models_domain import ExtractedPerson, ExtractedPlace
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(
        people=[ExtractedPerson(name="Ali", confidence=0.95)],
        places=[ExtractedPlace(name="Monal", confidence=0.9)],
        records=[ExtractedRecord(kind="event", title="lunch", when_phrase="today",
                                 people=["Ali"], places=["Monal"], confidence=0.9)]))
    _, (rec,) = _stored(o, "lunch with Ali at Monal today", db)
    assert _bodies(db, rec) == ["lunch with Ali at Monal is down for today", "lunch with Ali at Monal is today",
                                "I've got lunch with Ali at Monal down for today"]


@requires_db
def test_list_ack_humanizes_a_slug_name(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="grocery_item", title="eggs", status="open",
                        collection=ExtractedCollection(name="shopping_list",
                                                       checkable=True),
                        confidence=0.9)]))
    res = o.handle("add eggs to my shopping list", captured_at=NOW)
    assert "eggs" in res.message and "shopping list" in res.message and "_" not in res.message


@requires_db
def test_several_records_read_as_one_sentence(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="task", title="call the dentist", due_phrase="tomorrow",
                        status="open", confidence=0.9),
        ExtractedRecord(kind="task", title="pay rent", due_phrase="Friday", status="open", confidence=0.9),
        ExtractedRecord(kind="fact", title="wifi password is on the fridge", confidence=0.9)]))
    msg = o.handle("remind me to call the dentist tomorrow and pay rent on Friday, wifi is on the fridge",
                   captured_at=NOW).message
    assert re.fullmatch(r"(?:Okay|Got it|Sure), I'll remind you to call the dentist tomorrow, "
                        r"I'll remind you to pay rent on Fri, and wifi password is on the fridge\.", msg), msg
    assert msg.count("Got it") + msg.count("Noted") <= 1
