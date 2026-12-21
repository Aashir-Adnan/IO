"""Store acknowledgements are templates over what persist_store wrote —
no model call (rules/llm-boundaries.md, deterministic first)."""
import datetime as dt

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


@requires_db
def test_task_ack_names_the_due_day(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="task", title="call the dentist", due_phrase="tomorrow",
                        status="open", confidence=0.9)]))
    res = o.handle("Remind me to call the dentist tomorrow", captured_at=NOW)
    assert res.message == "Got it: call the dentist, due tomorrow."
    assert "acknowledge" not in fake_backend.calls


@requires_db
def test_list_item_ack_names_the_list(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="shopping_item", title="milk", status="open",
                        collection=ExtractedCollection(name="shopping list",
                                                       checkable=True),
                        confidence=0.9)]))
    res = o.handle("Add milk to my shopping list", captured_at=NOW)
    assert res.message == "Added milk to your shopping list."
    assert "acknowledge" not in fake_backend.calls


@requires_db
def test_occasion_only_ack(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(occasions=[
        ExtractedOccasion(name="Ali's birthday", date_phrase="December 20",
                          confidence=0.9)]))
    res = o.handle("Ali's birthday is on December 20", captured_at=NOW)
    assert res.message == "Noted: Ali's birthday, Sun 20 Dec."
    assert "still open" not in res.message
    assert "acknowledge" not in fake_backend.calls


@requires_db
def test_plain_note_ack(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="fact", title="wifi password is on the fridge",
                        confidence=0.9)]))
    res = o.handle("the wifi password is on the fridge", captured_at=NOW)
    assert res.message == "Noted: wifi password is on the fridge."


@requires_db
def test_event_ack_names_people_not_in_the_title(db, config, fake_backend, monkeypatch):
    from io_assistant.models_domain import ExtractedPerson
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(
        people=[ExtractedPerson(name="Nadia", confidence=0.95)],
        records=[ExtractedRecord(kind="event", title="dinner", when_phrase="yesterday",
                                 people=["Nadia"], confidence=0.9)]))
    res = o.handle("had dinner with Nadia yesterday", captured_at=NOW)
    assert res.message == "Noted: dinner with Nadia, yesterday."


@requires_db
def test_list_ack_humanizes_a_slug_name(db, config, fake_backend, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="grocery_item", title="eggs", status="open",
                        collection=ExtractedCollection(name="shopping_list",
                                                       checkable=True),
                        confidence=0.9)]))
    assert o.handle("add eggs to my shopping list",
                    captured_at=NOW).message == "Added eggs to your shopping list."
