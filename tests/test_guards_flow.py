"""Round 2 guards through the orchestrator on the real DB: one short question,
honest "can't", edits of the last record, two-people disambiguation, pronouns,
typos, general knowledge. FakeBackend stands in for the model only."""
import datetime as dt

import pytest
from sqlalchemy import func, select

from io_assistant.db import models as m
from io_assistant.models_domain import ExtractedPerson, ExtractedRecord, ExtractionResult
from io_assistant.orchestrator import Orchestrator
from io_assistant.resolve.dates import local_tz
from tests.conftest import requires_db

NOW = dt.datetime(2026, 12, 24, 10, 0, tzinfo=local_tz())


@pytest.fixture
def world(db, config, fake_backend, monkeypatch, stub_embedder):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: stub_embedder)
    fake_backend.set_intent("store")
    return Orchestrator(config, session_factory=lambda: db, backend=fake_backend), fake_backend, db


def _task(title, due=None, **kw):
    return ExtractedRecord(kind="task", title=title, status="open", due_phrase=due, confidence=0.9, **kw)


def _n(db, model=m.Record):
    return db.scalar(select(func.count()).select_from(model))


def _turn(o, text, prev=None, history=None):
    kw = {"ask": prev.ask} if prev is not None and prev.ask is not None else {}
    return o.handle(text, captured_at=NOW, history=history, **kw)


# ----------------------------------------------------------- unclear requests
@requires_db
@pytest.mark.parametrize("text", ["Remind me", "Call him tomorrow", "Add it to the list", "When is it?",
                                  "Open the folder", "Add to my shopping list", "Remember this"])
def test_underspecified_asks_one_question_and_stores_nothing(world, text):
    o, be, db = world
    res = o.handle(text, captured_at=NOW)
    assert res.message.endswith("?") and len(res.message.split()) <= 12
    assert _n(db) == 0 and _n(db, m.Person) == 0
    assert be.calls == []                      # no model call


@requires_db
def test_a_real_follow_up_still_goes_through(world):
    o, be, db = world
    be.set_extraction(ExtractionResult(records=[_task("buy bread")]))
    res = o.handle("Add it to the list", captured_at=NOW,
                   history="you: what should I buy?\nio: Bread and eggs.")
    assert not res.message.endswith("?") or "list" not in res.message.lower()
    assert "extract" in be.calls or "plan" in be.calls or "route" in be.calls


# -------------------------------------------------------------- cannot do
@requires_db
@pytest.mark.parametrize("text", ["Turn off the living room lights", "Text Dan that I'm on my way",
                                  "Pay my electricity bill online", "Order me a pizza", "Play some jazz",
                                  "Book me a flight to Lisbon next month", "Call my mom for me"])
def test_cannot_is_said_plainly_and_nothing_is_stored(world, text):
    o, be, db = world
    res = o.handle(text, captured_at=NOW)
    assert res.message.startswith("I can't")
    assert _n(db) == 0 and _n(db, m.Place) == 0 and _n(db, m.Item) == 0
    assert "texted" not in res.message.lower() and be.calls == []


@requires_db
def test_the_offered_reminder_is_stored_on_yes_and_dropped_on_no(world):
    o, be, db = world
    first = o.handle("Text Dan that I'm on my way", captured_at=NOW)
    assert first.ask is not None and first.message.endswith("Want me to set a reminder instead?")
    be.set_turns({"Remind me to text Dan that I'm on my way":
                  ("store", ExtractionResult(records=[_task("text Dan that I'm on my way")]))})
    done = _turn(o, "yes", first)
    assert _n(db) == 1 and "text Dan" in db.scalar(select(m.Record.title))
    again = o.handle("Order me a pizza", captured_at=NOW)
    no = _turn(o, "no thanks", again)
    assert no.message == "Okay." and _n(db) == 1
    assert done.ask is None


@requires_db
def test_a_note_to_self_about_texting_is_still_a_task(world):
    o, be, db = world
    be.set_extraction(ExtractionResult(records=[_task("text Dan", due="tomorrow")]))
    res = o.handle("Remind me to text Dan tomorrow", captured_at=NOW)
    assert _n(db) == 1 and res.message.startswith(("Okay", "Got it", "Sure"))


@requires_db
def test_habit_offer_then_yes(world):
    o, be, db = world
    t = ("My therapist said I should write down three good things each day, "
         "can you help me keep that up")
    res = o.handle(t, captured_at=NOW)
    assert res.message == "I can remind you every day to write down three good things. Want me to set that up?"
    assert _n(db) == 0
    be.set_turns({"Remind me every day to write down three good things":
                  ("store", ExtractionResult(records=[ExtractedRecord(
                      kind="task", title="write down three good things", status="open",
                      recurrence_phrase="every day", confidence=0.9)]))})
    _turn(o, "yes please", res)
    assert db.scalar(select(m.Record.recurrence_rule)) is not None


# ------------------------------------------------------- edits of the last record
@requires_db
def test_make_that_friday_edits_the_last_task(world):
    o, be, db = world
    be.set_extraction(ExtractionResult(records=[_task("call the bank")]))
    o.handle("Remind me to call the bank", captured_at=NOW)
    res = o.handle("make that Friday", captured_at=NOW, history="you: Remind me to call the bank\nio: Got it")
    assert _n(db) == 1
    rec = db.scalar(select(m.Record))
    assert rec.due_at.astimezone(local_tz()).date() == dt.date(2026, 12, 25)
    assert res.message == "Updated: call the bank, now tomorrow."


@requires_db
def test_actually_5pm_keeps_the_day_and_sets_the_time(world):
    o, be, db = world
    be.set_extraction(ExtractionResult(records=[_task("call the bank", due="tomorrow")]))
    o.handle("Remind me to call the bank tomorrow", captured_at=NOW)
    o.handle("actually 5pm", captured_at=NOW)
    due = db.scalar(select(m.Record.due_at)).astimezone(local_tz())
    assert (due.date(), due.hour, due.minute) == (dt.date(2026, 12, 25), 17, 0)
    assert _n(db) == 1


@requires_db
def test_scratch_that_removes_the_last_record(world):
    o, be, db = world
    be.set_extraction(ExtractionResult(records=[_task("buy milk")]))
    o.handle("Remind me to buy milk", captured_at=NOW)
    res = o.handle("never mind, undo that", captured_at=NOW)
    assert _n(db) == 0 and res.message == "Removed: buy milk."


@requires_db
def test_scratch_with_nothing_to_scratch_stores_nothing(world):
    o, be, db = world
    res = o.handle("Scratch that last one", captured_at=NOW)
    assert _n(db) == 0 and res.message.endswith("?") and be.calls == []


@requires_db
def test_cancel_it_with_nothing_stored_is_left_to_the_other_paths(world):
    o, be, db = world
    be.set_intent("query")
    res = o.handle("cancel it", captured_at=NOW)
    assert not res.message.startswith("I don't have anything from this chat")


@requires_db
def test_never_mind_with_nothing_to_undo_is_just_okay(world):
    o, be, db = world
    assert o.handle("never mind", captured_at=NOW).message == "Okay."
    assert _n(db) == 0


@requires_db
def test_an_edit_after_a_question_turn_does_not_touch_older_records(world):
    o, be, db = world
    be.set_extraction(ExtractionResult(records=[_task("buy milk")]))
    o.handle("Remind me to buy milk", captured_at=NOW)
    o.handle("Remind me", captured_at=NOW)                      # a clarify turn logs an utterance
    assert o.handle("scratch that", captured_at=NOW).message.startswith("I don't have")
    assert _n(db) == 1


@requires_db
def test_a_stale_record_is_not_what_that_means(world):
    o, be, db = world
    be.set_extraction(ExtractionResult(records=[_task("buy milk")]))
    o.handle("Remind me to buy milk", captured_at=NOW - dt.timedelta(hours=3))
    assert o.handle("scratch that", captured_at=NOW).message.startswith("I don't have")
    assert _n(db) == 1


# ------------------------------------------------- two people, one first name
def _two_dans(db):
    db.add_all([m.Person(canonical_name="Dan Okafor", aliases=[]), m.Person(canonical_name="Dan Reyes", aliases=[]),
                m.Person(canonical_name="Priya Nair", aliases=[])])
    db.flush()


@requires_db
@pytest.mark.parametrize("answer", ["the second one", "Dan Reyes", "Reyes", "2", "number two"])
def test_two_dans_ask_then_continue_with_the_chosen_one(world, answer):
    o, be, db = world
    _two_dans(db)
    be.set_turns({"Remind me to call Dan Reyes tomorrow":
                  ("store", ExtractionResult(records=[_task("call Dan Reyes", due="tomorrow")]))})
    first = o.handle("Remind me to call Dan tomorrow", captured_at=NOW)
    assert first.message == "Which Dan do you mean: Dan Okafor or Dan Reyes?"
    assert first.ask is not None and len(first.ask.candidates) == 2 and _n(db) == 0
    second = _turn(o, answer, first)
    assert _n(db) == 1 and "Dan Reyes" in db.scalar(select(m.Record.title))
    assert second.ask is None


@requires_db
def test_naming_one_dan_in_full_is_not_asked_about(world):
    o, be, db = world
    _two_dans(db)
    be.set_extraction(ExtractionResult(records=[_task("call Dan Okafor", due="tomorrow")]))
    res = o.handle("Remind me to call Dan Okafor tomorrow", captured_at=NOW)
    assert res.ask is None and _n(db) == 1


# ------------------------------------------------------------ pronoun referents
@requires_db
def test_her_means_the_person_the_last_turn_was_about(world):
    o, be, db = world
    _two_dans(db)
    be.set_turns({"remind me to call Priya Nair tomorrow":
                  ("store", ExtractionResult(records=[_task("call Priya Nair", due="tomorrow")]))})
    res = o.handle("remind me to call her tomorrow", captured_at=NOW,
                   history="you: Who is Priya?\nio: Here's what I have on Priya Nair:\n- Your dentist")
    assert _n(db) == 1 and "Priya Nair" in db.scalar(select(m.Record.title)) and res.ask is None


# ------------------------------------------------------------- typos and people
@requires_db
def test_typo_in_the_date_and_cue_still_stores_for_tomorrow(world):
    o, be, db = world
    be.set_extraction(ExtractionResult(records=[_task("cal the plummer", due="tomorow")]))
    res = o.handle("remnid me to cal the plummer tomorow", captured_at=NOW)
    assert res.intent_kind != "gate" and _n(db) == 1
    assert db.scalar(select(m.Record.due_at)).astimezone(local_tz()).date() == dt.date(2026, 12, 25)


def test_a_pronoun_is_not_stored_as_a_person():
    from io_assistant.extract.validate import enforce_task_cues
    r = ExtractionResult(people=[ExtractedPerson(name="Walter", confidence=.9), ExtractedPerson(name="him", confidence=.9),
                                 ExtractedPerson(name="the bank", confidence=.9), ExtractedPerson(name="my mom", confidence=.9)])
    r.records = [ExtractedRecord(kind="note", title="send him the recipe", people=["him", "Walter"], confidence=.9)]
    out = enforce_task_cues(r, "I met Walter and said I'd send him the recipe")
    assert [p.name for p in out.people] == ["Walter", "my mom"]
    assert out.records[0].people == ["Walter"]


# ------------------------------------------------------------ general knowledge
@requires_db
@pytest.mark.parametrize("q", ["What's the capital of Australia?", "Who won the World Cup in 2022?",
                               "Why is the sky blue?"])
def test_timeless_facts_are_explained_not_looked_up_in_memory(world, q):
    o, be, db = world
    be.set_explain("Canberra.")
    res = o.handle(q, captured_at=NOW)
    assert res.message == "Canberra." and "explain" in be.calls and "plan" not in be.calls
    assert _n(db) == 0


@requires_db
def test_unit_conversions_are_answered_in_python(world):
    # round 3: arithmetic and units never reach the model (route/answers.py)
    o, be, db = world
    res = o.handle("How many ounces in a pound?", captured_at=NOW)
    assert "16" in res.message and "explain" not in be.calls and _n(db) == 0


@requires_db
@pytest.mark.parametrize("q", ["What's the weather in Leeds tomorrow?", "How old is my passport?",
                               "What's the price of bitcoin today?"])
def test_live_or_personal_questions_are_not_general_knowledge(world, q):
    o, be, db = world
    be.set_explain("Never.")
    be.set_intent("query")
    o.handle(q, captured_at=NOW)
    assert "explain" not in be.calls


@requires_db
def test_when_is_my_appointment_with_her_names_the_day_and_time(world):
    o, be, db = world
    p = m.Person(canonical_name="Priya Nair", aliases=[], notes="my dentist")
    u = m.Utterance(text="seed", source="text", captured_at=NOW - dt.timedelta(days=2))
    db.add_all([p, u])
    db.flush()
    r = m.Record(kind="event", domain="health", title="Dentist appointment with Priya Nair",
                 occurred_at=dt.datetime(2026, 12, 29, 15, 0, tzinfo=local_tz()), source_utterance_id=u.id)
    db.add(r)
    db.flush()
    db.add(m.RecordPerson(record_id=r.id, person_id=p.id))
    db.flush()
    res = o.handle("when's my appointment with her?", captured_at=NOW,
                   history="you: Who is Priya?\nio: Here's what I have on Priya Nair:\n- Your dentist")
    assert "Tue at 3pm" in res.message
