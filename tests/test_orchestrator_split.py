"""Compound messages: a deterministic gate decides whether a message could hold
more than one request; only then one model call (`split_message`) rewrites it
into self-contained parts, and each part runs the normal per-utterance path.
The full message stays the one stored Utterance; every part's rows point at
it."""
import datetime as dt

import pytest

from io_assistant.backend.interface import BackendParseError
from io_assistant.db import models as m
from io_assistant.models_domain import ExtractedPerson, ExtractedRecord, ExtractionResult
from io_assistant.orchestrator import Orchestrator, _may_be_compound
from tests.conftest import requires_db

NOW = dt.datetime(2026, 12, 14, 12, 0, tzinfo=dt.timezone.utc)
GROCERIES_MOM = "I need to buy groceries for the party and i called mom today"


@pytest.fixture(autouse=True)
def _stub_embedder(monkeypatch):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: type("E", (), {
        "embed_one": lambda self, t: [0.0] * 768,
        "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})())


def _orch(config, db, fake_backend):
    return Orchestrator(config, session_factory=lambda: db, backend=fake_backend)


def _open_task(db, title):
    u = m.Utterance(text="x", source="text", captured_at=NOW)
    db.add(u); db.flush()
    r = m.Record(kind="task", title=title, status="open", source_utterance_id=u.id)
    db.add(r); db.flush()
    return r.id


def _get(db, rid):
    return db.query(m.Record).filter_by(id=rid).one()


def _task(title):
    return ("store", ExtractionResult(records=[ExtractedRecord(
        kind="task", title=title, status="open", confidence=0.9)]))


def _note(title, **kw):
    return ("store", ExtractionResult(records=[ExtractedRecord(
        kind="note", title=title, confidence=0.9)], **kw))


def _groceries_mom(db, fake_backend):
    mom = _open_task(db, "Call mom")
    groceries = _open_task(db, "Buy groceries")
    p1, p2 = "I need to buy groceries for the party", "I called mom today"
    fake_backend.set_split([p1, p2])
    fake_backend.set_turns({p1: _task("buy groceries for the party"),
                            p2: _note("called mom")})
    return mom, groceries


# --- the deterministic gate --------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    (GROCERIES_MOM, True),
    ("Remind me to call Sam, then book the flights", True),
    ("buy milk; call the plumber about the sink", True),
    ("I met Ali for lunch. He's moving to Berlin next month", True),
    ("I need to buy groceries also call the bank", True),
    ("Remind me to buy flowers for Maya on Friday", False),   # one clause
    ("buy milk and eggs", False),                              # short
    ("I called mum", False),
    ("what's on my list today", False),
    ("", False),
])
def test_compound_gate(text, expected):
    assert _may_be_compound(text) is expected


@requires_db
def test_single_clause_message_makes_no_split_call(config, db, fake_backend):
    fake_backend.set_intent("store")
    fake_backend.set_extraction(_task("renew the car insurance")[1])
    _orch(config, db, fake_backend).handle(
        "Remind me to renew the car insurance on December 18th", captured_at=NOW)
    assert "split" not in fake_backend.calls


# --- the groceries / mom example ----------------------------------------------

@requires_db
def test_compound_saves_the_new_task_and_asks_about_the_done_one(config, db, fake_backend):
    mom, groceries = _groceries_mom(db, fake_backend)

    res = _orch(config, db, fake_backend).handle(GROCERIES_MOM, captured_at=NOW)

    assert fake_backend.calls.count("split") == 1
    assert res.intent_kind == "gate" and res.gate_kind == "confirm_done"
    assert "Call mom" in res.message
    # the ack for the saved part comes first, the question last
    assert res.message.index("Did you finish") > 0
    assert db.query(m.Record).filter_by(title="buy groceries for the party",
                                        status="open").count() == 1
    assert _get(db, mom).status == "open" and _get(db, groceries).status == "open"
    # one stored utterance: the full original message, and the parts' rows point at it
    utts = db.query(m.Utterance).filter(m.Utterance.text != "x").all()
    assert [u.text for u in utts] == [GROCERIES_MOM]
    new = db.query(m.Record).filter_by(title="buy groceries for the party").one()
    assert new.source_utterance_id == utts[0].id


@requires_db
def test_compound_yes_closes_the_done_task_and_keeps_the_new_one(config, db, fake_backend):
    mom, groceries = _groceries_mom(db, fake_backend)
    o = _orch(config, db, fake_backend)
    gate = o.handle(GROCERIES_MOM, captured_at=NOW)

    res = o.handle("yes", captured_at=NOW, pending=gate.pending)

    assert res.intent_kind == "ack"
    assert _get(db, mom).status == "done" and _get(db, groceries).status == "open"
    assert db.query(m.Record).filter_by(title="buy groceries for the party").count() == 1
    assert db.query(m.Record).filter_by(title="called mom").count() == 0


@requires_db
def test_compound_no_leaves_it_open_and_stores_the_part(config, db, fake_backend):
    mom, _ = _groceries_mom(db, fake_backend)
    o = _orch(config, db, fake_backend)
    gate = o.handle(GROCERIES_MOM, captured_at=NOW)

    o.handle("no", captured_at=NOW, pending=gate.pending)

    assert _get(db, mom).status == "open"
    assert db.query(m.Record).filter_by(title="buy groceries for the party").count() == 1
    note = db.query(m.Record).filter_by(title="called mom").one()
    full = db.query(m.Utterance).filter_by(text=GROCERIES_MOM).one()
    assert note.source_utterance_id == full.id
    assert db.query(m.Utterance).filter(m.Utterance.text != "x").count() == 1


# --- more parts, failures, pronouns -------------------------------------------

@requires_db
def test_three_part_message(config, db, fake_backend):
    text = "Remind me to call Sam, buy milk on the way home and I met Ali for lunch today"
    parts = ["Remind me to call Sam", "buy milk on the way home",
             "I met Ali for lunch today"]
    fake_backend.set_split(parts)
    fake_backend.set_turns({parts[0]: _task("call Sam"),
                            parts[1]: _task("buy milk on the way home"),
                            parts[2]: _note("lunch with Ali")})

    res = _orch(config, db, fake_backend).handle(text, captured_at=NOW)

    assert res.intent_kind == "ack" and res.pending is None
    for title in ("call Sam", "buy milk on the way home", "lunch with Ali"):
        assert db.query(m.Record).filter_by(title=title).count() == 1
    full = db.query(m.Utterance).filter_by(text=text).one()
    assert {r.source_utterance_id for r in db.query(m.Record).filter(
        m.Record.title.in_(["call Sam", "buy milk on the way home", "lunch with Ali"]))} \
        == {full.id}


@requires_db
@pytest.mark.parametrize("bad", [BackendParseError("garbage"), [], ["   "]])
def test_split_failure_falls_back_to_the_whole_message(config, db, fake_backend, bad):
    fake_backend.set_split(bad)
    fake_backend.set_intent("store")
    fake_backend.set_extraction(_task("call Sam and book the flights")[1])

    res = _orch(config, db, fake_backend).handle(
        "Remind me to call Sam, then book the flights", captured_at=NOW)

    assert res.intent_kind == "ack"
    assert db.query(m.Record).filter_by(title="call Sam and book the flights").count() == 1


@requires_db
def test_split_that_invents_content_is_rejected(config, db, fake_backend):
    """Deterministic check on the model's parts: a part whose words aren't in
    the message is invented — use the whole message instead."""
    fake_backend.set_split(["Remind me to call Sam", "book the flights to Tokyo for Maria"])
    fake_backend.set_intent("store")
    fake_backend.set_extraction(_task("call Sam and book the flights")[1])
    _orch(config, db, fake_backend).handle(
        "Remind me to call Sam, then book the flights", captured_at=NOW)
    assert db.query(m.Record).filter_by(title="call Sam and book the flights").count() == 1
    assert "book the flights to Tokyo for Maria" not in (fake_backend.last_context or "")


@requires_db
def test_pronouns_carry_over_into_parts(config, db, fake_backend):
    text = "Sarah's party is on Saturday, remind me to invite her and buy her a gift"
    parts = ["Sarah's party is on Saturday", "remind me to invite Sarah to the party",
             "remind me to buy Sarah a gift"]
    fake_backend.set_split(parts)
    fake_backend.set_turns({
        parts[0]: _note("Sarah's party", people=[ExtractedPerson(name="Sarah", confidence=0.9)]),
        parts[1]: _task("invite Sarah to the party"),
        parts[2]: _task("buy Sarah a gift"),
    })

    res = _orch(config, db, fake_backend).handle(text, captured_at=NOW)

    assert res.intent_kind == "ack"
    assert fake_backend.split_inputs == [text]
    for title in ("Sarah's party", "invite Sarah to the party", "buy Sarah a gift"):
        assert db.query(m.Record).filter_by(title=title).count() == 1


@requires_db
def test_gates_beyond_the_first_are_queued(config, db, fake_backend):
    """Two parts that each want a yes/no: the first is asked, the second
    queued and asked after the first is answered."""
    mom = _open_task(db, "Call mom")
    vet = _open_task(db, "Walk the dog")
    text = "I called mom this morning and also walked the dog after lunch"
    p1, p2 = "I called mom this morning", "I walked the dog after lunch"
    fake_backend.set_split([p1, p2])
    fake_backend.set_turns({p1: _note("called mom"), p2: _note("walked the dog")})
    o = _orch(config, db, fake_backend)

    first = o.handle(text, captured_at=NOW)
    assert first.intent_kind == "gate" and "Call mom" in first.message

    second = o.handle("yes", captured_at=NOW, pending=first.pending)
    assert _get(db, mom).status == "done"
    assert second.intent_kind == "gate" and "Walk the dog" in second.message

    third = o.handle("no", captured_at=NOW, pending=second.pending)
    assert third.intent_kind == "ack" and third.pending is None
    assert _get(db, vet).status == "open"
    assert db.query(m.Record).filter_by(title="walked the dog").count() == 1


def test_parts_plan_concurrently_only_on_cloud_backends(config):
    from io_assistant.orchestrator import _parallel_parts_allowed
    config.backend.provider = "local"
    assert _parallel_parts_allowed(config) is False
    config.backend.provider = "anthropic"
    assert _parallel_parts_allowed(config) is True
    config.backend.provider = "hybrid"
    assert _parallel_parts_allowed(config) is True


@requires_db
def test_missed_completion_inside_a_part_is_stored_on_the_one_row(config, db, fake_backend):
    """A part that reads as a completion but matches no open task ("I finished
    the marathon") is stored as news, reusing the compound message's row —
    which keeps its marker and is never deleted."""
    text = "I finished the marathon this morning and remind me to call Sam tomorrow"
    p1, p2 = "I finished the marathon this morning", "remind me to call Sam tomorrow"
    fake_backend.set_split([p1, p2])
    fake_backend.set_turns({p1: _note("finished the marathon"), p2: _task("call Sam")})

    res = _orch(config, db, fake_backend).handle(text, captured_at=NOW)

    assert res.intent_kind == "ack", res.message
    full = db.query(m.Utterance).filter_by(text=text).one()
    assert full.marker == "compound"
    assert db.query(m.Utterance).filter(m.Utterance.text != "x").count() == 1
    for title in ("finished the marathon", "call Sam"):
        assert db.query(m.Record).filter_by(title=title).one().source_utterance_id == full.id


@requires_db
def test_missed_completion_part_that_turns_out_a_question_keeps_the_row(config, db, fake_backend):
    text = "I finished the marathon this morning and remind me to call Sam tomorrow"
    p1, p2 = "I finished the marathon this morning", "remind me to call Sam tomorrow"
    fake_backend.set_split([p1, p2])
    fake_backend.set_turns({p1: ("query", ExtractionResult()), p2: _task("call Sam")})
    fake_backend.set_answer("ok")

    _orch(config, db, fake_backend).handle(text, captured_at=NOW)

    assert db.query(m.Utterance).filter_by(text=text).count() == 1
    assert db.query(m.Record).filter_by(title="call Sam").count() == 1
