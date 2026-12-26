"""Live bug 2026-12-25: "What is my fiance's name?" answered right but the card
said "104 MEMORIES USED": the count was every row packed into the phrasing
prompt. A question about one person's relation to the user is answered from
that person's own rows; the card counts the memories the answer used."""
import datetime as dt

import pytest

from io_assistant.db import models as m
from io_assistant.orchestrator import Orchestrator
from io_assistant.resolve.dates import local_tz
from tests.conftest import requires_db

NOW = dt.datetime(2026, 12, 25, 10, 0, tzinfo=local_tz())
_TOPICS = ["gym", "groceries", "car", "dentist", "rent", "books", "garden", "travel",
           "work", "music", "bills", "cooking"]


def _rec(db, title, kind="note", person=None):
    u = m.Utterance(text=title, source="text", captured_at=NOW)
    db.add(u)
    db.flush()
    r = m.Record(kind=kind, domain="other", title=title, attributes={}, source_utterance_id=u.id)
    db.add(r)
    db.flush()
    if person is not None:
        db.add(m.RecordPerson(record_id=r.id, person_id=person.id))
    return r


@pytest.fixture
def world(db, config, fake_backend, monkeypatch, stub_embedder):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: stub_embedder)
    for i in range(120):                       # a lived-in memory: 120 unrelated rows
        _rec(db, f"{_TOPICS[i % len(_TOPICS)]} note number {i}")
    sara = m.Person(canonical_name="Sara Malik", aliases=[], notes="my fiancee")
    db.add(sara)
    db.flush()
    _rec(db, "Sara Malik is my fiancee", kind="fact", person=sara)
    db.flush()
    # the planner's broad lookup, the phrasing model answering right
    fake_backend.set_intent("query")
    fake_backend.set_plan({"subqueries": [{"target_type": "record"}], "answer_shape": "text"})
    fake_backend.set_answer("Your fiancée is Sara Malik.")
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    o._embedder = stub_embedder
    return o, fake_backend, db


def _sources(res):
    return sum(c.count for c in res.cards if c.type == "sources")


@pytest.mark.parametrize("text", [
    "What is my fiance's name?",
    "whats my fiancée's name",
    "What's my fiance called?",
    "Who is my fiance?",
    "who's my fiancee",
    "my fiance's name?",
    "What is my fiancé's name",
    "remind me what my fiance's name is?",
])
@requires_db
def test_a_relation_question_uses_only_that_persons_memories(world, text):
    o, _, _ = world
    res = o.handle(text, captured_at=NOW)
    assert "Sara Malik" in res.message
    assert 1 <= _sources(res) <= 3, res.cards


@pytest.mark.parametrize("text", ["What is my boss's name?", "Who is my landlord?"])
@requires_db
def test_an_unknown_relation_uses_no_memory(world, text):
    o, be, _ = world
    be.set_answer("I don't have that.")
    res = o.handle(text, captured_at=NOW)
    assert _sources(res) == 0


@requires_db
def test_a_broad_question_never_counts_the_whole_prompt(world):
    o, be, _ = world
    be.set_answer("You went to the gym on note number 0.")
    res = o.handle("when did I last go to the gym?", captured_at=NOW)
    assert _sources(res) <= 10, res.cards


@pytest.mark.parametrize("text,reply", [
    ("Say hello", "Hello."),
    ("say hi", "Hi!"),
    ("hello", "Hello! What can I do for you?"),
    ("Say hello to my fiance", "Hello, Sara!"),        # still names her: one memory, not 121
    ("tell me a joke", "Why did the scarecrow win an award? He was outstanding in his field."),
    ("count to three", "One, two, three."),
])
@requires_db
def test_a_reply_that_uses_no_memory_shows_no_memory_card(world, text, reply):
    o, be, _ = world
    be.set_answer(reply)
    res = o.handle(text, captured_at=NOW)
    assert _sources(res) <= 1, res.cards


# ---- which rows an answer used (pure) ------------------------------------------
from io_assistant.query.cited import cited_ids  # noqa: E402

_ROWS = [(1, "Sara Malik is my fiancee"), (2, "gym note number 3"),
         (3, "Dentist on Friday"), (4, "Bought oat milk for coffee"),
         (5, "Team planning meeting with Helen"), (6, "Pay the electricity bill")]


@pytest.mark.parametrize("answer,ids", [
    ("Your fiancée is Sara Malik.", [1]),
    ("Sara.", []),                                   # a first word alone is no citation
    ("Hello.", []),
    ("Your dentist appointment is Friday.", [3]),
    ("You like oat milk in your coffee.", [4]),
    ("You have a planning meeting with Helen.", [5]),
    ("- Pay the electricity bill\n- Dentist on Friday", [3, 6]),
    ("I don't know.", []),
    ("The weather looks fine.", []),
])
def test_cited_rows(answer, ids):
    assert cited_ids(answer, _ROWS) == ids


@requires_db
def test_a_reply_that_uses_no_memory_has_no_truncation_note(world, config):
    o, be, _ = world
    o._query._max_chars = 2000          # the prompt holds only part of the 121 rows
    be.set_answer("Hello.")
    res = o.handle("Say hello", captured_at=NOW)
    assert "Showing" not in res.message and _sources(res) == 0
