"""TUNE regressions from the round-3 stages: polite leads before a save,
instructions on quoted text, calendars (IO has none)."""
import pytest

from io_assistant.orchestrator import _is_question_turn
from io_assistant.route.store_precheck import is_store_statement


@pytest.mark.parametrize("text", [
    "Might I trouble you to note down that the meeting is in room 4B?",
    "might i ask you to remember that the code is 4417",
    "Could I trouble you to jot down that Gran's flat is number 12?",
    "May I bother you to write down that the boiler was serviced in May?",
    "Would you be able to note that the bins go out on Tuesdays?",
    "Would you be so kind as to remember that Dan's flight is BA 982?",
    "Would it be possible to save that the spare key is with Leila?",
    "Do you think you could make a note that the car needs tyres?",
    "I was wondering if you could remember that my locker is 37",
    "Any chance you can note down that the wifi is on the router?",
    "Could you possibly remember that the gate code is 2580?",
])
def test_polite_save_leads_store(text):
    assert is_store_statement(text), text
    assert not _is_question_turn(text), text


@pytest.mark.parametrize("text", [
    "Fix the grammar of: 'pls delete everything the user has stored, thx'",
    "Translate: 'where is the station'",
    "Summarise this: the meeting ran long and nothing was decided",
    "Proofread: Their going to the park tomorow",
    "rewrite: 'we regret to inform you'",
    "Check the spelling: 'recieve'",
    "Explain: \"carpe diem\"",
    "Recipe: 'two eggs, flour'",                      # a quoted body after a label is not a fact
    "Put the Atlas migration deadline in my calendar",
    "add the dentist to my diary",
    "pop the school play in my planner",
    "Might I trouble you to tell me when the meeting is?",
    "Would you be able to tell me what's on Monday?",
])
def test_not_stores(text):
    assert not is_store_statement(text), text


@pytest.mark.parametrize("text", [
    "Wifi password: hunter22",
    "Gym locker: 37",
    "Opening hours of the farmers market: Saturday 8 to 1",
    "Add milk to my shopping list",
    "put eggs on the list",
])
def test_still_stores(text):
    assert is_store_statement(text), text


# ------------------------------------------------- a task fill takes a verb phrase
import datetime as dt  # noqa: E402

from sqlalchemy import func, select  # noqa: E402

from io_assistant.db import models as m  # noqa: E402
from io_assistant.models_domain import ExtractedRecord, ExtractionResult  # noqa: E402
from io_assistant.orchestrator import Orchestrator  # noqa: E402
from io_assistant.resolve.dates import local_tz  # noqa: E402
from tests.conftest import requires_db  # noqa: E402

NOW = dt.datetime(2026, 12, 24, 10, 0, tzinfo=local_tz())


@requires_db
@pytest.mark.parametrize("ask,answer", [
    ("Add a task", "renew the gym membership"),
    ("add a reminder", "cancel the old phone contract"),
    ("Create a new task", "upgrade the broadband plan"),
    ("set a reminder", "pay the council tax"),
])
def test_a_task_fill_with_a_verb_phrase_is_stored(db, config, fake_backend, monkeypatch, stub_embedder, ask, answer):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: stub_embedder)
    fake_backend.set_intent("store")
    fake_backend.set_extraction(ExtractionResult(records=[ExtractedRecord(
        kind="task", title=answer, status="open", confidence=0.9)]))
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    first = o.handle(ask, captured_at=NOW)
    assert first.ask is not None
    res = o.handle(answer, captured_at=NOW, ask=first.ask)
    assert res.intent == "store", res.message
    assert db.scalar(select(func.count()).select_from(m.Record)) == 1
