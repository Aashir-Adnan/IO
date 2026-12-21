"""People recall + memory routing in the orchestrator: questions about known
people / places / items and first-person memory questions go to memory before
the model planner, and never reach the file agent."""
from __future__ import annotations

import datetime as dt

from tests.conftest import StubEmbedder, requires_db
from tests.test_query_profile import _seed_maya
from io_assistant.agent.types import AgentTurn
from io_assistant.orchestrator import Orchestrator

NOW = dt.datetime(2026, 12, 14, 12, 0, tzinfo=dt.timezone.utc)


def _orch(config, fake_backend, db):
    config.agent.enabled = True        # the agent is there; it must not be used
    fake_backend.set_agent_turns([AgentTurn("I don't have information.", [])])
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    o._embedder = StubEmbedder()
    return o


def _no_model(fake_backend):
    return not ({"decide", "route", "plan", "phrase", "agent_step"} & set(fake_backend.calls))


@requires_db
def test_who_is_maya_is_a_template_summary(config, fake_backend, db):
    _seed_maya(db)
    o = _orch(config, fake_backend, db)
    res = o.handle("Who is Maya?", captured_at=NOW)
    assert res.intent == "query" and res.intent_kind == "answer"
    assert res.message.startswith("Here's what I have on Maya")
    assert "Maya is your sister" in res.message and "Birthday: 14 March" in res.message
    assert "timestamp" not in res.message and "2026-12" not in res.message
    assert _no_model(fake_backend)


@requires_db
def test_where_does_maya_work_goes_to_memory_not_the_agent(config, fake_backend, db):
    _seed_maya(db)
    o = _orch(config, fake_backend, db)
    res = o.handle("Where does Maya work now?", captured_at=NOW)
    assert "design studio" in res.message
    assert res.intent == "query"
    assert _no_model(fake_backend)

    res = o.handle("Where does Maya live and work?", captured_at=NOW)
    assert "Lisbon" in res.message and "design studio" in res.message


@requires_db
def test_unknown_person_gets_a_plain_nothing(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    res = o.handle("Who is Zara Khan?", captured_at=NOW)
    assert res.message == "I don't have anything on Zara Khan yet."
    assert _no_model(fake_backend)


@requires_db
def test_known_person_with_nothing_linked(config, fake_backend, db):
    from io_assistant.db import models as m
    db.add(m.Person(canonical_name="Omar", aliases=[]))
    db.flush()
    o = _orch(config, fake_backend, db)
    res = o.handle("Where does Omar work?", captured_at=NOW)
    assert res.message == "I don't have anything on Omar yet."
    assert "agent_step" not in fake_backend.calls


@requires_db
def test_first_person_question_skips_the_planner_and_the_agent(config, fake_backend, db):
    from io_assistant.db import models as m
    u = m.Utterance(text="x", source="text", captured_at=NOW)
    db.add(u)
    db.flush()
    db.add(m.Record(kind="fact", domain="other", title="I play Deadlock",
                    attributes={}, source_utterance_id=u.id))
    db.flush()
    fake_backend.set_plan({"subqueries": [{"target_type": "record"}],
                           "answer_shape": "text"})
    fake_backend.set_answer("You play Deadlock.")
    o = _orch(config, fake_backend, db)
    res = o.handle("What games do I play?", captured_at=NOW)
    assert res.intent == "query"
    assert res.message == "You play Deadlock."
    assert "decide" not in fake_backend.calls and "route" not in fake_backend.calls
    assert "agent_step" not in fake_backend.calls


@requires_db
def test_first_person_question_with_nothing_found_does_not_reach_the_agent(
        config, fake_backend, db):
    fake_backend.set_plan({"subqueries": [{"target_type": "record"}],
                           "answer_shape": "text"})
    o = _orch(config, fake_backend, db)
    res = o.handle("What's my chess rating?", captured_at=NOW)
    assert res.intent == "query"
    assert res.message == "I don't have anything on that yet."
    assert "agent_step" not in fake_backend.calls


@requires_db
def test_file_questions_still_reach_the_files_path(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    fake_backend.set_intent("unknown")
    o.handle("What's my disk usage?", captured_at=NOW)
    assert "agent_step" in fake_backend.calls


@requires_db
def test_each_part_of_a_compound_message_gets_the_memory_route(config, fake_backend, db):
    _seed_maya(db)
    o = _orch(config, fake_backend, db)
    fake_backend.set_split(["Who is Maya?", "Where does Maya work now?"])
    res = o.handle("Who is Maya and also where does Maya work now?", captured_at=NOW)
    assert "Here's what I have on Maya" in res.message
    assert "design studio" in res.message
    assert not ({"decide", "route", "plan", "agent_step"} & set(fake_backend.calls))
