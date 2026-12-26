"""Edit/delete commands resolve against stored records; never stored as notes.
Invented wordings; the DB is real, the model is never called."""
import datetime as dt

import pytest
from sqlalchemy import func, select

from io_assistant.db import models as m
from io_assistant.orchestrator import Orchestrator
from io_assistant.resolve.dates import local_tz
from io_assistant.route.mutate import parse_mutation
from tests.conftest import requires_db

NOW = dt.datetime(2026, 12, 24, 10, 0, tzinfo=local_tz())


@pytest.mark.parametrize("t,kind,target", [
    ("Delete the car insurance task", "drop", "the car insurance task"),
    ("please remove my dentist reminder", "drop", "my dentist reminder"),
    ("Cancel the reminder about the bins", "drop", "the reminder about the bins"),
    ("scrap the gym booking task", "drop", "the gym booking task"),
    ("get rid of the note about the boiler", "drop", "the note about the boiler"),
    ("Take bananas off my shopping list", "drop", "bananas"),
    ("cross the ladder off the hardware list", "drop", "the ladder"),
    ("Remove oat milk from the groceries", "drop", "oat milk"),
    ("ditch the parcel reminder, it came already", "drop", "the parcel reminder"),
    ("Move the plumber to Tuesday", "move", "the plumber"),
    ("push my haircut to next Friday", "move", "my haircut"),
    ("Reschedule the vet appointment for the 3rd of January", "move", "the vet appointment"),
    ("could you shift the team lunch to 1pm", "move", "the team lunch"),
    ("Change the car insurance renewal to January 12th", "move", "the car insurance renewal"),
    ("make the passport task due on Monday", "move", "the passport task"),
    ("Make the gift reminder earlier, the 27th", "move", "the gift reminder"),
    ("The bins task should be Thursday not Wednesday", "move", "The bins task"),
    ("put the descale kettle task back to next week", "move", "the descale kettle task"),
    ("Rename my grocery list to Weekly shop", "text", "my grocery list to Weekly shop"),
    ("fix the typo in my note about the boiler", "text", "in my note about the boiler"),
])
def test_parse(t, kind, target):
    mu = parse_mutation(t)
    assert mu is not None and mu.kind == kind and mu.target == target, (t, mu)


@pytest.mark.parametrize("t", [
    "Delete that", "remind me to delete the old photos tomorrow", "How do I delete a file?",
    "Can you move the meeting?", "I moved the car", "Change of plans", "move on", "Cancel",
    "I need to change the oil", "Where do I move to?",
])
def test_not_a_mutation(t):
    assert parse_mutation(t) is None


@pytest.fixture
def world(db, config, fake_backend, monkeypatch, stub_embedder):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: stub_embedder)
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    u = m.Utterance(text="seed", source="text", captured_at=NOW - dt.timedelta(hours=3), resolved_intent="store")
    db.add(u)
    db.flush()
    for title, kind, status, due in [
            ("Renew the car insurance", "task", "open", dt.datetime(2027, 1, 5, tzinfo=local_tz())),
            ("Call the plumber", "task", "open", dt.datetime(2026, 12, 26, 9, 0, tzinfo=local_tz())),
            ("Buy a birthday gift for Mom", "task", "open", None),
            ("milk", "grocery", "open", None), ("eggs", "grocery", "open", None),
            ("Dentist with Priya", "event", None, None),
            ("Call Dan Okafor", "task", "open", None), ("Call Dan Reyes", "task", "open", None)]:
        db.add(m.Record(kind=kind, domain="home", title=title, status=status, due_at=due,
                        source_utterance_id=u.id))
    db.flush()
    return o, fake_backend, db


def _count(db):
    return db.scalar(select(func.count()).select_from(m.Record))


def _rec(db, title):
    return db.execute(select(m.Record).where(m.Record.title == title)).scalar_one()


@requires_db
@pytest.mark.parametrize("t,title", [
    ("Delete the car insurance task", "Renew the car insurance"),
    ("remove the plumer reminder", "Call the plumber"),
    ("Drop the gift for mom task, I'm doing it online", "Buy a birthday gift for Mom"),
    ("Take milk off my grocery list", "milk"),
])
def test_drop_closes_the_match_and_stores_nothing(world, t, title):
    o, be, db = world
    before = _count(db)
    res = o.handle(t, captured_at=NOW)
    assert res.message.startswith("Removed: "), res.message
    assert _rec(db, title).status == "dropped" and _count(db) == before
    assert be.calls == []


@requires_db
def test_move_sets_the_new_date(world):
    o, be, db = world
    res = o.handle("Move the plumber to Tuesday", captured_at=NOW)
    r = _rec(db, "Call the plumber")
    assert r.due_at.astimezone(local_tz()).date() == dt.date(2026, 12, 29) and "Moved" in res.message
    o.handle("push the plumber to 5pm", captured_at=NOW)          # time only: same day
    r = _rec(db, "Call the plumber")
    assert (r.due_at.astimezone(local_tz()).date(), r.due_at.astimezone(local_tz()).hour) == (dt.date(2026, 12, 29), 17)


@requires_db
def test_ambiguous_asks_which(world):
    o, be, db = world
    res = o.handle("Delete the call Dan task", captured_at=NOW)
    assert "Which one" in res.message and "Okafor" in res.message and "Reyes" in res.message
    assert _rec(db, "Call Dan Okafor").status == "open"


@requires_db
def test_no_match_says_so_and_stores_nothing(world):
    o, be, db = world
    before = _count(db)
    res = o.handle("Delete the task about Zanzibar", captured_at=NOW)
    assert "couldn't find" in res.message and _count(db) == before and be.calls == []


@requires_db
def test_text_edit_is_honest(world):
    o, be, db = world
    res = o.handle("Rename my grocery list to Weekly shop", captured_at=NOW)
    assert "can't" in res.message and be.calls == []


@requires_db
def test_unrelated_imperative_falls_through(world):
    o, be, db = world
    be.set_intent("store")
    o.handle("set the table for dinner at 7", captured_at=NOW)
    assert be.calls                                  # went on to the normal path
