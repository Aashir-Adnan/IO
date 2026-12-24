"""Conversational task completion: the regex pre-check, the deterministic
close, the which-one gate, and the `complete_record` capability."""
import datetime as dt

import pytest

from io_assistant.db import models as m
from io_assistant.models_domain import (
    ExtractedRecord, ExtractionResult, Plan, Step,
)
from io_assistant.orchestrator import Orchestrator
from tests.conftest import requires_db

NOW = dt.datetime(2026, 9, 10, 12, 0, tzinfo=dt.timezone.utc)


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
    """Re-read a record: Orchestrator.handle() closes the session it was
    handed, so instances from before the call are expunged."""
    return db.query(m.Record).filter_by(id=rid).one()


# --- the behavioural contract the pre-check regexes must satisfy ------------

@pytest.mark.parametrize("text,expected", [
    ("I finished the expense report", "done"),
    ("crossed the plants off", "done"),
    ("mark the dentist thing done", "done"),
    ("that's done", "done"),
    ("cancel the dentist task", "dropped"),
    ("forget the milk", "dropped"),
    # Finding 3: the object marker after the drop verb must be a real
    # definite article, not just "any word" — otherwise ordinary new bare-
    # imperative tasks get silently discarded instead of stored.
    ("drop off the kids at school", None),
    ("skip leg day this week", None),
    # "scrap" + a real definite article ("the") still reads as a
    # completion-attempt, so this one must stay "dropped".
    ("scrap the old couch this weekend", "dropped"),
    ("I did the laundry", "done"),
    ("took care of the dentist appointment", "done"),
    ("I need to buy groceries", None),
    # A completion refers to something IO already knows about; an indefinite
    # object is new information, so leave it to the planner.
    ("I did a 5k run this morning", None),
    ("I finished a book last night", None),
    ("set up a meeting with Ali", None),
    ("did I finish the report?", None),
    ("have I finished the report", None),
    ("what did I finish today?", None),
    ("remind me to water the plants", None),
    ("", None),
    # watch/read/listen/play/visit close list items; they need an explicit "I"
    # (a bare "read the report" / "play the song" is a request, not news)
    ("I watched Dune Part Two", "done"),
    ("I just watched the new Batman", "done"),
    ("I read Project Hail Mary", "done"),
    ("finished watching Severance", "done"),
    ("I finished reading the Hobbit", "done"),
    ("I listened to the Huberman episode", "done"),
    ("I played Elden Ring", "done"),
    ("I visited the Louvre", "done"),
    ("read the report", None),
    ("play the song", None),
    ("I watched a movie last night", None),
    ("I read that taxes are going up", None),
    ("did I watch Dune?", None),
    # apostrophe-less contractions
    ("ive finished the report", "done"),
    ("im done with the report", "done"),
    ("I'm done with the report", "done"),
    ("i’ve finished the report", "done"),
])
def test_complete_precheck_contract(config, fake_backend, text, expected):
    o = Orchestrator(config, session_factory=lambda: None, backend=fake_backend)
    assert o._complete_precheck(text) == expected


@requires_db
def test_finishing_a_task_closes_it_without_a_duplicate(config, db, fake_backend):
    rid = _open_task(db, "submit the expense report")
    before = db.query(m.Record).count()

    res = _orch(config, db, fake_backend).handle(
        "I finished the expense report", captured_at=NOW)

    r = _get(db, rid)
    assert r.status == "done" and r.completed_at is not None
    assert db.query(m.Record).count() == before   # no new record
    assert res.intent_kind == "ack"
    assert "plan" not in fake_backend.calls and "decide" not in fake_backend.calls


@requires_db
def test_cancelling_a_task_drops_it(config, db, fake_backend):
    rid = _open_task(db, "call the dentist")
    res = _orch(config, db, fake_backend).handle(
        "cancel the dentist task", captured_at=NOW)
    assert _get(db, rid).status == "dropped" and res.intent_kind == "ack"


@requires_db
def test_completion_with_nothing_open_stores_the_fact(config, db, fake_backend):
    """No open task matches, so "I finished the marathon" is news, not a state
    change: it falls through to the normal store path (nothing is lost), and
    the utterance flushed by the completion attempt is reused, not doubled."""
    config.backend.decide = "combined"
    fake_backend.set_decide(Plan(steps=[Step(kind="store", extraction=ExtractionResult(
        records=[ExtractedRecord(kind="fact", domain="fitness",
                                 title="finished the marathon", confidence=0.9)]))]))
    text = "I finished the marathon"
    _orch(config, db, fake_backend).handle(text, captured_at=NOW)
    utts = db.query(m.Utterance).filter_by(text=text).all()
    assert len(utts) == 1 and utts[0].marker != "complete"
    rec = db.query(m.Record).filter_by(title="finished the marathon").one()
    assert rec.source_utterance_id == utts[0].id


@requires_db
def test_missed_completion_routed_elsewhere_leaves_no_stray_utterance(config, db, fake_backend):
    config.backend.decide = "combined"
    fake_backend.set_decide(Plan(steps=[Step(kind="unknown")]))
    text = "I finished the marathon"
    _orch(config, db, fake_backend).handle(text, captured_at=NOW)
    assert db.query(m.Utterance).filter_by(text=text, marker="complete").count() == 0
    assert db.query(m.Utterance).filter_by(text=text).count() == 0


@requires_db
def test_complete_record_action_with_nothing_open_still_acks(config, db, fake_backend):
    config.backend.decide = "combined"
    fake_backend.set_decide(Plan(steps=[Step(
        kind="action", action="complete_record", args={"what": "laundry"})]))
    before = db.query(m.Record).count()
    res = _orch(config, db, fake_backend).handle("laundry's sorted", captured_at=NOW)
    assert res.intent_kind == "ack" and db.query(m.Record).count() == before


@pytest.mark.parametrize("text,phrase", [
    ("I sorted out the write-off", "the write-off"),
    ("mark the write-off done", "the write-off"),
    ("I finished the sign-off", "the sign-off"),
    ("I watched Dune Part Two", "Dune Part Two"),
    ("finished watching Severance", "Severance"),
    ("im done with the report", "the report"),
])
def test_completion_phrase_keeps_hyphenated_titles(text, phrase):
    from io_assistant.orchestrator import _completion_phrase
    assert _completion_phrase(text) == phrase


@requires_db
def test_i_watched_closes_a_watchlist_item(config, db, fake_backend):
    u = m.Utterance(text="x", source="text", captured_at=NOW)
    db.add(u); db.flush()
    c = m.Collection(kind_slug="watchlist", name="watchlist",
                     synonyms=["watchlist"], field_hint={"checkable": True})
    r = m.Record(kind="watchlist", title="Dune Part Two", status="open",
                 source_utterance_id=u.id)
    db.add_all([c, r]); db.flush()
    res = _orch(config, db, fake_backend).handle(
        "I watched Dune Part Two", captured_at=NOW)
    assert _get(db, r.id).status == "done" and res.intent_kind == "ack"


@requires_db
def test_i_need_to_still_stores_a_new_open_task(config, db, fake_backend):
    config.backend.decide = "combined"
    fake_backend.set_decide(Plan(steps=[Step(kind="store", extraction=ExtractionResult(
        records=[ExtractedRecord(kind="task", title="buy groceries",
                                 status="open", confidence=0.9)]))]))
    _orch(config, db, fake_backend).handle("I need to buy groceries", captured_at=NOW)
    assert db.query(m.Record).filter_by(title="buy groceries", status="open").count() == 1


@requires_db
def test_ambiguous_completion_gates_then_reply_closes_the_pick(config, db, fake_backend):
    a = _open_task(db, "call the dentist")
    b = _open_task(db, "book the dentist follow-up")
    o = _orch(config, db, fake_backend)

    gate = o.handle("mark the dentist thing done", captured_at=NOW)
    assert gate.intent_kind == "gate" and gate.pending is not None

    reply = o.handle("the first one", captured_at=NOW, pending=gate.pending)
    assert _get(db, a).status == "done" and _get(db, b).status == "open"
    assert reply.intent_kind == "ack"


@requires_db
def test_ambiguous_gate_lists_candidates_in_a_stable_order(config, db, fake_backend):
    _open_task(db, "call the dentist")
    _open_task(db, "book the dentist follow-up")
    o = _orch(config, db, fake_backend)
    first = o.handle("mark the dentist thing done", captured_at=NOW)
    second = o.handle("mark the dentist thing done", captured_at=NOW)
    assert first.pending.candidate_ids == second.pending.candidate_ids
    assert first.pending.candidate_ids == sorted(first.pending.candidate_ids)
    assert "1. call the dentist" in first.message


@requires_db
def test_unclear_reply_re_gates_without_closing_anything(config, db, fake_backend):
    a = _open_task(db, "call the dentist")
    b = _open_task(db, "book the dentist follow-up")
    o = _orch(config, db, fake_backend)
    gate = o.handle("mark the dentist thing done", captured_at=NOW)
    again = o.handle("hmm", captured_at=NOW, pending=gate.pending)
    assert again.intent_kind == "gate" and again.pending is not None
    assert _get(db, a).status == "open" and _get(db, b).status == "open"


@requires_db
def test_stale_gate_never_recloses_an_already_closed_task(config, db, fake_backend):
    a = _open_task(db, "call the dentist")
    b = _open_task(db, "book the dentist follow-up")
    o = _orch(config, db, fake_backend)
    gate = o.handle("mark the dentist thing done", captured_at=NOW)
    assert gate.pending.candidate_ids == [a, b]

    closed = _get(db, a)          # closed out of band, after the gate went out
    closed.status = "dropped"
    db.flush()

    res = o.handle("the first one", captured_at=NOW, pending=gate.pending)

    a_row, b_row = _get(db, a), _get(db, b)
    assert a_row.status == "dropped" and a_row.completed_at is None
    assert b_row.status == "open"
    assert res.intent_kind == "gate" and res.pending.candidate_ids == [b]


@requires_db
def test_gate_reply_acks_when_every_candidate_is_gone(config, db, fake_backend):
    a = _open_task(db, "call the dentist")
    b = _open_task(db, "book the dentist follow-up")
    o = _orch(config, db, fake_backend)
    gate = o.handle("mark the dentist thing done", captured_at=NOW)

    for rid in (a, b):
        _get(db, rid).status = "done"
    db.flush()

    res = o.handle("the first one", captured_at=NOW, pending=gate.pending)
    assert res.intent_kind == "ack" and res.pending is None
    assert _get(db, a).completed_at is None   # untouched, not re-stamped


# --- Task 6: the complete_record capability --------------------------------

@requires_db
def test_decide_complete_record_action_closes_the_task(config, db, fake_backend):
    # Text the pre-check deliberately leaves alone, so the decide/action path
    # is what does the work here.
    config.backend.decide = "combined"
    rid = _open_task(db, "water the plants")
    fake_backend.set_decide(Plan(steps=[
        Step(kind="action", action="complete_record", args={"what": "the plants"})]))
    res = _orch(config, db, fake_backend).handle("the plants are sorted", captured_at=NOW)
    assert "decide" in fake_backend.calls
    assert _get(db, rid).status == "done" and res.intent_kind == "ack"


@requires_db
def test_complete_record_action_falls_back_to_the_utterance_text(config, db, fake_backend):
    config.backend.decide = "combined"
    rid = _open_task(db, "water the plants")
    fake_backend.set_decide(Plan(steps=[
        Step(kind="action", action="complete_record", args={})]))
    _orch(config, db, fake_backend).handle("the plants", captured_at=NOW)
    assert _get(db, rid).status == "done"


# --- Task 17: checkable collection items complete like tasks/chores --------

# --- Finding 1: speculative completion for a store step the regex precheck
# already let through (the task's own verb restated in past tense) ----------

@requires_db
def test_speculative_completion_asks_before_closing(config, db, fake_backend):
    """'I called the dentist' restates the task's own verb, not one of the
    generic _DONE_VERB vocabulary words, so the regex precheck misses it. The
    speculative check may notice the match but must never close silently: it
    asks a yes/no question and leaves the task open."""
    o = Orchestrator(config, session_factory=lambda: None, backend=fake_backend)
    assert o._complete_precheck("I called the dentist") is None

    rid = _open_task(db, "call the dentist")
    before = db.query(m.Record).count()
    _store_turn(fake_backend, "I called the dentist")

    res = _orch(config, db, fake_backend).handle(
        "I called the dentist", captured_at=NOW)

    assert res.intent_kind == "gate" and res.pending is not None
    assert "Did you finish" in res.message and "call the dentist" in res.message
    assert _get(db, rid).status == "open"
    assert db.query(m.Record).count() == before
    # The verbatim utterance is kept even before the user answers.
    assert db.query(m.Utterance).filter_by(text="I called the dentist").count() == 1


@requires_db
def test_speculative_completion_ambiguous_gates(config, db, fake_backend):
    a = _open_task(db, "call the dentist")
    b = _open_task(db, "call the vet")
    _store_turn(fake_backend, "I called the dentist and vet")

    res = _orch(config, db, fake_backend).handle(
        "I called the dentist and vet", captured_at=NOW)

    assert res.intent_kind == "gate" and res.pending is not None
    assert set(res.pending.candidate_ids) == {a, b}
    assert _get(db, a).status == "open" and _get(db, b).status == "open"


@requires_db
def test_speculative_ambiguous_gate_pick_closes_and_no_stores(config, db, fake_backend):
    a = _open_task(db, "call the dentist")
    b = _open_task(db, "call the vet")
    _store_turn(fake_backend, "I called the dentist and vet")
    o = _orch(config, db, fake_backend)

    gate = o.handle("I called the dentist and vet", captured_at=NOW)
    picked = o.handle("2", captured_at=NOW, pending=gate.pending)
    assert _get(db, b).status == "done" and _get(db, a).status == "open"
    assert picked.intent_kind == "ack"

    gate = o.handle("I called the dentist and vet", captured_at=NOW)
    before = db.query(m.Record).count()
    o.handle("no", captured_at=NOW, pending=gate.pending)
    assert _get(db, a).status == "open"
    assert db.query(m.Record).count() == before + 1


# --- bug: a NEW task that resembles an open one must never close it --------

def _store_turn(fake_backend, title, kind="note"):
    fake_backend.set_intent("store")
    fake_backend.set_extraction(ExtractionResult(records=[ExtractedRecord(
        kind=kind, title=title, status="open" if kind == "task" else None,
        confidence=0.9)]))


@requires_db
@pytest.mark.parametrize("text,existing,new_title", [
    ("note a task: call mum about christmas", "Call mum", "call mum about christmas"),
    ("I need to buy groceries for the party", "Buy groceries", "buy groceries for the party"),
    ("add a task to renew my passport next month", "Renew passport", "renew my passport"),
    ("remind me to email Sam the slides", "Email Sam", "email Sam the slides"),
    ("buy groceries for the party", "Buy groceries", "buy groceries for the party"),
    ("call mum tomorrow about christmas", "Call mum", "call mum about christmas"),
])
def test_new_task_never_closes_a_similar_open_one(config, db, fake_backend,
                                                   text, existing, new_title):
    rid = _open_task(db, existing)
    _store_turn(fake_backend, new_title, kind="task")

    res = _orch(config, db, fake_backend).handle(text, captured_at=NOW)

    assert res.intent_kind == "ack", res.message
    assert res.pending is None
    old = _get(db, rid)
    assert old.status == "open" and old.completed_at is None
    assert db.query(m.Record).filter_by(title=new_title, status="open").count() == 1


@pytest.mark.parametrize("text,expected", [
    ("note a task: call mum about christmas", True),
    ("add a task to renew my passport next month", True),
    ("create a reminder for the vet", True),
    ("remind me to email Sam the slides", True),
    ("remember to water the plants", True),
    ("task: book flights", True),
    ("I need to buy groceries for the party", True),
    ("I have to call the bank", True),
    ("gotta fix the sink", True),
    ("I should call mum", True),
    ("I want to read Dune", True),
    ("I'm going to call mum", True),
    ("I'll call mum", True),
    ("I will call mum", True),
    ("we must pay rent", True),
    ("put milk on my to-do list", True),
    ("todo: laundry", True),
    ("call mum tomorrow", True),
    ("pay rent next week", True),
    ("call mum later", True),
    ("call mum tonight", True),
    ("call mum on Friday", True),
    ("pay the bill by the 15th", True),
    ("pay the bill by Friday", True),
    ("I called mum", False),
    ("I called the dentist", False),
    ("finally sorted the garage", False),
    ("bought groceries", False),
])
def test_speculative_guard_word_list(text, expected):
    from io_assistant.orchestrator import _speculative_guard
    assert _speculative_guard(text) is expected


@requires_db
def test_past_tense_restatement_yes_closes(config, db, fake_backend):
    rid = _open_task(db, "Call mum")
    _store_turn(fake_backend, "called mum")
    o = _orch(config, db, fake_backend)
    before = db.query(m.Record).count()

    gate = o.handle("I called mum", captured_at=NOW)
    assert gate.intent_kind == "gate" and "Call mum" in gate.message
    assert _get(db, rid).status == "open"

    res = o.handle("yes", captured_at=NOW, pending=gate.pending)
    r = _get(db, rid)
    assert r.status == "done" and r.completed_at is not None
    assert res.intent_kind == "ack"
    assert db.query(m.Record).count() == before   # no duplicate note


@requires_db
@pytest.mark.parametrize("reply", ["no", "nope, it's a new one", "hmm"])
def test_past_tense_restatement_no_stores_the_note(config, db, fake_backend, reply):
    rid = _open_task(db, "Call mum")
    _store_turn(fake_backend, "called mum")
    o = _orch(config, db, fake_backend)
    before = db.query(m.Record).count()

    gate = o.handle("I called mum", captured_at=NOW)
    res = o.handle(reply, captured_at=NOW, pending=gate.pending)

    assert _get(db, rid).status == "open"
    assert res.intent_kind == "ack" and res.pending is None
    assert db.query(m.Record).count() == before + 1
    assert db.query(m.Record).filter_by(title="called mum").count() == 1
    # Stored against the same utterance row the gate kept, not a second one.
    assert db.query(m.Utterance).filter_by(text="I called mum").count() == 1


@requires_db
def test_speculative_completion_does_not_false_positive_on_a_new_note(config, db, fake_backend):
    """Negative case: an unrelated brand-new note, with unrelated open tasks
    present, must still store normally rather than close_record matching a
    false positive."""
    _open_task(db, "call the dentist")
    _open_task(db, "buy groceries")
    before = db.query(m.Record).count()
    fake_backend.set_intent("store")
    fake_backend.set_extraction(ExtractionResult(records=[ExtractedRecord(
        kind="note", title="Sarah's birthday is in March", confidence=0.9)]))

    res = _orch(config, db, fake_backend).handle(
        "Sarah's birthday is in March", captured_at=NOW)

    assert db.query(m.Record).filter_by(
        title="Sarah's birthday is in March").count() == 1
    assert db.query(m.Record).count() == before + 1
    assert res.intent_kind == "ack"


@requires_db
def test_speculative_completion_skipped_on_gated_store_replay(config, db, fake_backend, monkeypatch):
    """A replay of an already-gated store (confirmed=True) must not re-run
    the speculative completion check at all."""
    import io_assistant.orchestrator as orch_mod

    calls = []
    orig = orch_mod.Orchestrator._speculative_complete

    def spy(self, *a, **k):
        calls.append(1)
        return orig(self, *a, **k)

    monkeypatch.setattr(orch_mod.Orchestrator, "_speculative_complete", spy)

    rid = _open_task(db, "call the dentist")
    o = _orch(config, db, fake_backend)
    from io_assistant.orchestrator import PendingStore

    pending = PendingStore(
        utterance_id=-1,
        extraction=ExtractionResult(records=[ExtractedRecord(
            kind="note", title="I called the dentist", confidence=0.9)]),
        text="I called the dentist", source="text", captured_at=NOW,
    )
    # Simulate a real gated utterance row for existing_utterance_id to attach to.
    u = m.Utterance(text="I called the dentist", source="text", captured_at=NOW)
    db.add(u); db.flush()
    pending.utterance_id = u.id

    o.handle("I called the dentist", captured_at=NOW, pending=pending)

    assert calls == []   # never invoked on a gated-store replay
    assert _get(db, rid).status == "open"   # untouched — replay stores, doesn't complete


@requires_db
def test_watched_it_closes_a_checkable_collection_item(config, db, fake_backend):
    """_checkable_kinds() must union in Task 16's checkable_kinds(session), so
    a completion phrase closes a watchlist item the same way it closes a
    task/chore. (The existing pre-check verb list doesn't recognise "watched"
    as a done-verb — orthogonal to this task's scope — so this uses "mark ...
    done" phrasing, which the pre-check already matches.)"""
    u = m.Utterance(text="x", source="text", captured_at=NOW)
    db.add(u); db.flush()
    c = m.Collection(kind_slug="watchlist", name="watchlist",
                     synonyms=["watchlist", "movies to watch"],
                     field_hint={"checkable": True})
    r = m.Record(kind="watchlist", title="Dune Part Two", status="open",
                 source_utterance_id=u.id)
    db.add_all([c, r]); db.flush()
    res = _orch(config, db, fake_backend).handle(
        "mark Dune Part Two done", captured_at=NOW)
    assert _get(db, r.id).status == "done" and res.intent_kind == "ack"


# --- backlog regressions (main 3ca305d, local qwen3): a reminder / add /
# future phrasing must never close anything, whichever path it takes --------

_BACKLOG = [
    ("Remind me to renew the car insurance on December 18th",
     "task", "renew the car insurance"),
    ("Pick up the dry cleaning tomorrow at 5pm", "task", "pick up the dry cleaning"),
    ("We're going to Lisbon from March 6th to March 12th 2027", "event", "Lisbon trip"),
    ("Remind me to buy flowers for Maya on Friday", "task", "buy flowers for Maya"),
    ("Add a task: renew the car insurance by December 18th",
     "task", "renew the car insurance"),
]
_BACKLOG_OPEN = ["send the Q4 report", "book the dentist", "lend camera to Sam",
                 "send Q4 report to Jordan"]


def _backlog_setup(db, fake_backend, kind, title):
    ids = [_open_task(db, t) for t in _BACKLOG_OPEN]
    fake_backend.set_intent("store")
    fake_backend.set_extraction(ExtractionResult(records=[ExtractedRecord(
        kind=kind, title=title, status="open" if kind == "task" else None,
        confidence=0.9)]))
    return ids


def _assert_nothing_closed_one_new(db, ids, title, res):
    assert res.intent_kind == "ack", res.message
    assert res.pending is None
    for rid in ids:
        r = _get(db, rid)
        assert r.status == "open" and r.completed_at is None
    assert db.query(m.Record).filter_by(title=title).count() == 1


@requires_db
@pytest.mark.parametrize("text,kind,title", _BACKLOG)
def test_backlog_phrasing_stores_and_closes_nothing(config, db, fake_backend,
                                                    text, kind, title):
    ids = _backlog_setup(db, fake_backend, kind, title)
    res = _orch(config, db, fake_backend).handle(text, captured_at=NOW)
    _assert_nothing_closed_one_new(db, ids, title, res)


@requires_db
@pytest.mark.parametrize("text,kind,title", _BACKLOG)
@pytest.mark.parametrize("picked", _BACKLOG_OPEN[:2] + [None])
def test_model_complete_record_on_a_reminder_stores_instead(config, db, fake_backend,
                                                            text, kind, title, picked):
    """The decide model wrongly picks complete_record: add/remind/future cues
    route it to a store, never to a close."""
    config.backend.decide = "combined"
    ids = _backlog_setup(db, fake_backend, kind, title)
    fake_backend.set_decide(Plan(steps=[Step(
        kind="action", action="complete_record",
        args={"what": picked} if picked else {})]))
    res = _orch(config, db, fake_backend).handle(text, captured_at=NOW)
    # reminder requests skip the model planner (route/reminder.py); the
    # guard in _action_complete_record still covers the other new-work cues
    _assert_nothing_closed_one_new(db, ids, title, res)
