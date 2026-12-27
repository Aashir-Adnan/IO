"""Situation-linked reminders: "remind me to get toothpaste on my next grocery
run" is stored undated on the Groceries list, said back plainly (never a
"couldn't ground the date" gate), and surfaced when the context comes up.
Real DB; the model is only the (faked) extractor."""
import datetime as dt
import re

import pytest
from sqlalchemy import select

from io_assistant.db import models as m
from io_assistant.models_domain import ExtractedRecord, ExtractionResult
from io_assistant.orchestrator import Orchestrator, PendingContextDone
from io_assistant.route.context import has_trigger, parse_trigger, plate_block
from io_assistant.route.reminder import is_reminder_request
from tests.conftest import StubEmbedder, requires_db

NOW = dt.datetime(2026, 12, 24, 12, 0, tzinfo=dt.timezone.utc)
WEEK = NOW + dt.timedelta(days=7)

# (sentence, context key, words the stored title must contain)
STORES = [
    ("Can you remind me to get toothpaste on my next grocery run", "list:groceries", "toothpaste"),
    ("Can you remind me to get toothpaste the next time I go for grocery?", "list:groceries", "toothpaste"),
    ("remind me to buy eggs next time I go grocery shopping", "list:groceries", "eggs"),
    ("next time I go to the supermarket get oat milk", "list:groceries", "oat milk"),
    ("remind me to pick up batteries on my next supermarket trip", "list:groceries", "batteries"),
    ("on my next shopping trip remind me to get bin bags", "list:groceries", "bin bags"),
    ("remind me to get toothpaste next time i go for groceries", "list:groceries", "toothpaste"),
    ("pls remind me get milk next time im at the shops", "list:groceries", "milk"),
    ("remind me to get toothpaste on my next grocry run", "list:groceries", "toothpaste"),
    ("could you please remind me to get dog food on my next trip to the supermarket", "list:groceries", "dog food"),
    ("remind me to get paracetamol next time I'm at the pharmacy", "place:pharmacy", "paracetamol"),
    ("next time I go to the chemist, remind me to ask about my prescription", "place:pharmacy", "prescription"),
    ("when I get to the hardware store remind me to buy wood glue", "place:hardware store", "wood glue"),
    ("On my next trip to the hardware store, pick up a 10mm drill bit", "place:hardware store", "drill bit"),
    ("Next time I talk to Dan, ask about the loan", "person:dan", "loan"),
    ("next time I see Maya remind me to give her the casserole dish", "person:maya", "dish"),
    ("when I see Priya tell her thanks for the lift", "person:priya", "thanks"),
    ("whenever I speak to Tom ask him about the ladder", "person:tom", "ladder"),
    ("remind me to ask Sarah about the keys next time I see Sarah", "person:sarah", "keys"),
    ("before I leave for the airport remind me to charge the power bank", "place:airport", "power bank"),
    ("before I head to the office remind me to print the contract", "place:office", "contract"),
    ("when I'm at the post office remind me to buy stamps", "place:post office", "stamps"),
    ("next time I go to the library remind me to return the atlas", "place:library", "atlas"),
    ("remind me when I get home to feed the cat", "place:home", "feed the cat"),
    ("ok so next time I'm in town remind me to get a haircut", "place:town", "haircut"),
    ("next time I go to the garden centre remind me to buy compost", "place:garden centre", "compost"),
    ("I need to remember to buy stamps when I'm at the post office", "place:post office", "stamps"),
]
NOT_TRIGGERS = [
    "Remind me tomorrow to go grocery shopping",
    "Remind me on Friday to get toothpaste",
    "Remind me to call mum next week",
    "What do I need from the grocery store?",
    "I'm out of toothpaste",
    "I went to the pharmacy yesterday",
    "Did I get toothpaste on my last grocery run?",
    "next time I go to the pharmacy will be a nightmare",
    "I bought toothpaste at the supermarket",
    "Remind me to get toothpaste",
    "done with the toothpaste",
    "heading to the supermarket, anything to pick up?",
]


@pytest.mark.parametrize("text,key,_", STORES)
def test_trigger_grammar(text, key, _):
    t = parse_trigger(text)
    assert t is not None and t.key == key, (text, t)
    assert is_reminder_request(text)


@pytest.mark.parametrize("text", NOT_TRIGGERS)
def test_not_a_trigger(text):
    assert not has_trigger(text) and parse_trigger(text) is None


def _orch(config, fake_backend, db, rec=None):
    fake_backend.set_intent("query")
    # a fresh extraction per call, as the real model gives (shape_trigger mutates it)
    fake_backend.extract = lambda u, now, context=None: ExtractionResult(
        records=[rec.model_copy(deep=True)] if rec else [])
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    o._embedder = StubEmbedder()
    return o


def _open(db):
    return db.execute(select(m.Record).where(m.Record.status == "open")).scalars().all()


@requires_db
@pytest.mark.parametrize("text,key,words", STORES)
def test_stored_undated_on_its_context(config, fake_backend, db, text, key, words):
    o = _orch(config, fake_backend, db)
    res = o.handle(text, captured_at=NOW)
    assert res.intent == "store" and res.intent_kind == "ack", res.message
    assert "couldn" not in res.message and "Reply" not in res.message
    assert "remind you" in res.message and "due" not in res.message and "no date" not in res.message
    (rec,) = _open(db)
    assert rec.due_at is None and rec.occurred_at is None
    assert rec.attributes["context"]["key"] == key
    assert words in rec.title.lower() and "next" not in rec.title.lower().split()[:1]
    assert "route" not in fake_backend.calls


@requires_db
def test_model_dates_inside_the_trigger_are_dropped_not_gated(config, fake_backend, db):
    """The user's live bug: the extractor read "next grocery run" as a due date."""
    rec = ExtractedRecord(kind="task", title="get toothpaste on my next grocery run",
                          due_phrase="next grocery run", status="open", confidence=0.9)
    o = _orch(config, fake_backend, db, rec)
    res = o.handle("Can you remind me to get toothpaste on my next grocery run", captured_at=NOW)
    assert res.intent_kind == "ack" and "Before I store" not in res.message
    assert res.message.endswith("remind you to get toothpaste on your next grocery run.")
    (row,) = _open(db)
    assert row.title == "toothpaste" and row.kind == "groceries"
    assert row.due_at is None


@requires_db
def test_groceries_list_is_created_when_missing_and_reused_after(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    o.handle("remind me to get toothpaste on my next grocery run", captured_at=NOW)
    colls = db.execute(select(m.Collection)).scalars().all()
    assert [c.name for c in colls] == ["Groceries"]
    o.handle("remind me to buy eggs on my next supermarket trip", captured_at=NOW)
    assert len(db.execute(select(m.Collection)).scalars().all()) == 1
    assert {r.kind for r in _open(db)} == {"groceries"}


@requires_db
def test_week_later_the_context_brings_it_back(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    o.handle("Can you remind me to get toothpaste on my next grocery run", captured_at=NOW)
    fake_backend.calls.clear()
    res = o.handle("I'm going for groceries, anything I need to pick up?", captured_at=WEEK)
    assert "toothpaste" in res.message and "back from groceries" in res.message
    assert fake_backend.calls == []          # SQL + template, no model at all
    assert [r.status for r in _open(db)] == ["open"]


@requires_db
@pytest.mark.parametrize("ask", [
    "I'm going for groceries, anything to pick up?",
    "heading to the supermarket, what do I need?",
    "what do I need from the grocery store",
    "im off to the shops anything I should get",
    "Anything on my grocery list for the shops?",
    "just got to the supermarket what did I need",
])
def test_grocery_phrasings_surface_it(config, fake_backend, db, ask):
    o = _orch(config, fake_backend, db)
    o.handle("remind me to get toothpaste on my next grocery run", captured_at=NOW)
    res = o.handle(ask, captured_at=WEEK)
    assert "toothpaste" in res.message, ask


@requires_db
@pytest.mark.parametrize("store,ask,word", [
    ("next time I go to the pharmacy remind me to get vitamins", "heading to the pharmacy, anything to grab?", "vitamins"),
    ("next time I go to the chemist remind me to get vitamins", "popping to the pharmacy, anything I need?", "vitamins"),
    ("next time I see Dan ask about the loan", "seeing Dan tomorrow, anything to bring up?", "loan"),
    ("next time I talk to Maya remind me to return the dish", "talking to Maya later, anything I should mention?", "dish"),
    ("when I get to the hardware store remind me to buy wood glue", "what do I need from the hardware store?", "wood glue"),
])
def test_other_contexts_surface_it(config, fake_backend, db, store, ask, word):
    o = _orch(config, fake_backend, db)
    o.handle(store, captured_at=NOW)
    assert word in o.handle(ask, captured_at=WEEK).message


@requires_db
@pytest.mark.parametrize("text", [
    "what did I buy at the supermarket yesterday?",
    "I bought toothpaste at the grocery store",
    "add milk to the grocery list",
    "what's the capital of France?",
    "I'm going to the cinema, anything good on?",
])
def test_unrelated_turns_are_not_hijacked(config, fake_backend, db, text):
    o = _orch(config, fake_backend, db)
    o.handle("remind me to get toothpaste on my next grocery run", captured_at=NOW)
    assert "toothpaste" not in o.handle(text, captured_at=WEEK).message


@requires_db
def test_nothing_waiting_falls_through(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    fake_backend.set_answer("Here you go")
    res = o.handle("I'm going for groceries, anything to pick up?", captured_at=WEEK)
    assert "back from" not in res.message


@requires_db
def test_list_that_already_has_items_shows_them_too(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    o.handle("remind me to buy eggs on my next grocery run", captured_at=NOW)
    db.add(m.Record(kind="groceries", title="milk", status="open", attributes={},
                    source_utterance_id=db.execute(select(m.Utterance.id)).scalars().first()))
    db.flush()
    msg = o.handle("heading to the supermarket, what do I need?", captured_at=WEEK).message
    assert "eggs" in msg and "milk" in msg


@requires_db
def test_two_contexts_at_once(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    o.handle("remind me to get toothpaste on my next grocery run", captured_at=NOW)
    o.handle("next time I go to the pharmacy remind me to get vitamins", captured_at=NOW)
    msg = o.handle("going to the pharmacy and then the supermarket, anything to get?", captured_at=WEEK).message
    assert "toothpaste" in msg and "vitamins" in msg


@requires_db
def test_back_from_offers_then_ticks_off(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    o.handle("remind me to get toothpaste on my next grocery run", captured_at=NOW)
    o.handle("remind me to buy eggs on my next grocery run", captured_at=NOW)
    res = o.handle("back from groceries", captured_at=WEEK)
    assert res.intent_kind == "gate" and isinstance(res.pending, PendingContextDone)
    assert "?" in res.message and len(_open(db)) == 2        # asked, nothing changed yet
    done = o.handle("yes", captured_at=WEEK, pending=res.pending)
    assert "Ticked off 2" in done.message and _open(db) == []
    assert "back from" not in o.handle("heading to the supermarket, anything to get?", captured_at=WEEK).message


@requires_db
def test_back_from_no_leaves_them_open(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    o.handle("remind me to get toothpaste on my next grocery run", captured_at=NOW)
    res = o.handle("I'm back from the supermarket", captured_at=WEEK)
    assert isinstance(res.pending, PendingContextDone)
    o.handle("no", captured_at=WEEK, pending=res.pending)
    assert len(_open(db)) == 1


@requires_db
def test_person_is_linked_and_listed_on_the_plate(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    o.handle("Next time I talk to Dan, ask about the loan", captured_at=NOW)
    o.handle("remind me to get toothpaste on my next grocery run", captured_at=NOW)
    assert db.execute(select(m.RecordPerson)).scalars().all()
    block = plate_block(db)
    assert "When you're with Dan:" in block and "When you're shopping for groceries:" in block
    assert "loan" in block and "toothpaste" in block


@requires_db
def test_plate_query_gets_the_block_appended(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    o.handle("remind me to get toothpaste on my next grocery run", captured_at=NOW)
    fake_backend.set_answer("Nothing due today.")
    res = o.handle("what's on my plate?", captured_at=WEEK)
    assert "toothpaste" in res.message and "When you're" in res.message


@requires_db
def test_plain_dated_reminder_is_unchanged(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    res = o.handle("Remind me tomorrow to go grocery shopping", captured_at=NOW)
    assert res.intent_kind == "ack" and "no date" not in res.message
    assert all("context" not in (r.attributes or {}) for r in _open(db))


def test_golden_triggers_file_is_well_formed():
    import importlib.util
    from pathlib import Path
    sp = importlib.util.spec_from_file_location("golden_checks", Path(__file__).parent / "golden" / "checks.py")
    checks = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(checks)
    spec = checks.load_triggers()
    ids = [c["id"] for c in spec["cases"]]
    assert 20 <= len(ids) == len(set(ids))
    assert all(c["cat"] in spec["categories"] and ("say" in c) != ("turns" in c) for c in spec["cases"])


# ---------------------------------------------------------------- aliases
def _store_toothpaste(o):
    o.handle("remind me to get toothpaste next time I go on a grocery run", captured_at=NOW)


@requires_db
@pytest.mark.parametrize("ask", [
    "I'm at Kroger, what do I need to get?", "just got to Costco anything to pick up?",
    "heading to Trader Joe's, what do I need?", "at Tesco what did I need", "going to Aldi anything to get?",
    "I'm at Costko, what do I need to get?",          # typo
])
def test_alias_via_seed_table(config, fake_backend, db, ask):
    o = _orch(config, fake_backend, db)
    _store_toothpaste(o)
    assert "toothpaste" in o.handle(ask, captured_at=WEEK).message


@requires_db
@pytest.mark.parametrize("teach", [
    "Fairway is where I get groceries", "I shop at Fairway", "Fairway = groceries",
    "I usually get my groceries from Fairway", "Fairway counts as groceries",
])
def test_alias_taught_in_a_prior_turn(config, fake_backend, db, teach):
    o = _orch(config, fake_backend, db)
    _store_toothpaste(o)
    ack = o.handle(teach, captured_at=NOW).message
    assert "Fairway counts as groceries" in ack
    assert "toothpaste" in o.handle("I'm at Fairway, what do I need to get?", captured_at=WEEK).message
    assert "already count" in o.handle(teach, captured_at=WEEK).message


@requires_db
def test_alias_via_place_entity_attributes(config, fake_backend, db):
    db.add(m.Place(name="Quik Mart", type="supermarket"))
    db.add(m.Place(name="Dunmore Rx", type="chemist", aliases=["the pharmacy on Dunmore"]))
    db.flush()
    o = _orch(config, fake_backend, db)
    _store_toothpaste(o)
    o.handle("next time I go to the pharmacy remind me to get vitamins", captured_at=NOW)
    assert "toothpaste" in o.handle("I'm at Quik Mart, what do I need?", captured_at=WEEK).message
    assert "vitamins" in o.handle("I'm at Dunmore Rx, what do I need?", captured_at=WEEK).message


@requires_db
def test_unknown_chain_asks_one_question_then_remembers(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    _store_toothpaste(o)
    res = o.handle("I'm at Fairway, what do I need to get?", captured_at=WEEK)
    assert res.intent_kind == "gate" and "Is Fairway where you get groceries?" in res.message
    assert "toothpaste" in res.message and res.message.count("?") == 1
    assert fake_backend.calls == [] or "plan" not in fake_backend.calls
    yes = o.handle("yes", captured_at=WEEK, pending=res.pending)
    assert "Fairway counts as groceries" in yes.message and "toothpaste" in yes.message
    assert "toothpaste" in o.handle("at Fairway again, what do I need?", captured_at=WEEK).message


@requires_db
def test_unknown_chain_no_remembers_nothing(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    _store_toothpaste(o)
    res = o.handle("I'm at Fairway, what do I need to get?", captured_at=WEEK)
    assert "won't" in o.handle("no", captured_at=WEEK, pending=res.pending).message
    assert db.execute(select(m.Record).where(m.Record.kind == "context_alias")).first() is None


@requires_db
def test_two_contexts_match_one_place(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    _store_toothpaste(o)
    o.handle("next time I go to the pharmacy remind me to get vitamins", captured_at=NOW)
    o.handle("Walmart is where I get my pharmacy", captured_at=NOW)        # taught on top of the seed
    msg = o.handle("I'm at Walmart, what do I need?", captured_at=WEEK).message
    assert "toothpaste" in msg and "vitamins" in msg


@requires_db
def test_no_false_trigger_without_waiting_items(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    for t in ("I'm at Kroger, what do I need to get?", "I'm at Fairway, what do I need?"):
        res = o.handle(t, captured_at=WEEK)
        assert res.intent_kind != "gate" and "waiting" not in res.message
    _store_toothpaste(o)
    res = o.handle("I'm at the library, anything to pick up?", captured_at=WEEK)   # waiting, but elsewhere
    assert "toothpaste" not in res.message
    db.add(m.Person(canonical_name="Dan Okafor"))
    db.flush()
    res = o.handle("I'm at Dan's, anything to bring up?", captured_at=WEEK)        # a person, not a place
    assert res.intent_kind != "gate"


@requires_db
def test_teaching_does_not_catch_ordinary_statements(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    for t in ("Dan is a doctor", "I shop at lunch", "my sister is where I get inspiration"):
        o.handle(t, captured_at=NOW)
    assert db.execute(select(m.Record).where(m.Record.kind == "context_alias")).first() is None


# ---- the live exchange: the model split one sentence into two records, one dated "today"
LIVE = [
    "Remind me to get toothpaste and next time I go to Kroger's",
    "Remind me to get toothpaste next time I go to Kroger",
    "remind me to get toothpaste and next time I'm at Kroger's",
    "remind me to get toothpaste when I go to Costco",
]


@requires_db
@pytest.mark.parametrize("text", LIVE)
def test_extra_model_records_fold_into_one_undated_task(config, fake_backend, db, text):
    fake_backend.set_intent("query")
    fake_backend.extract = lambda u, now, context=None: ExtractionResult(records=[
        ExtractedRecord(kind="task", title="get toothpaste", due_phrase="today", status="open", confidence=0.9),
        ExtractedRecord(kind="task", title="pick up groceries", status="open", confidence=0.8)])
    o = Orchestrator(config, session_factory=lambda: db, backend=fake_backend)
    o._embedder = StubEmbedder()
    res = o.handle(text, captured_at=NOW)
    (rec,) = _open(db)
    assert rec.due_at is None and rec.occurred_at is None
    assert "toothpaste" in rec.title.lower() and "groceries" not in rec.title.lower()
    assert rec.attributes["trigger"] and rec.attributes["context"]
    # one natural sentence, in the user's own words, no date, no "Got it: ..." list
    assert res.message.count("remind you to get toothpaste") == 1, res.message
    assert re.search(r"(next time|when) you(?:'re| go| are)", res.message), res.message
    assert not re.search(r"today|due|no date|Got it:", res.message), res.message


@requires_db
def test_stored_trigger_answers_the_earlier_question(config, fake_backend, db):
    o = _orch(config, fake_backend, db)
    o.handle("Remind me to get toothpaste and next time I go to Kroger's", captured_at=NOW)
    res = o.handle("What do I need to get from the grocery store next time?", captured_at=WEEK)
    assert "toothpaste" in res.message, res.message


@pytest.mark.parametrize("trigger,said", [
    ("next time I go to Kroger's", "next time you go to Kroger's"),
    ("when I'm at the post office", "when you're at the post office"),
    ("on my next grocery run", "on your next grocery run"),
    ("next time I see Maya", "next time you see Maya"),
])
def test_waiting_reply_is_second_person(trigger, said):
    from types import SimpleNamespace
    from io_assistant.route.context import waiting_clause
    rec = SimpleNamespace(id=1, title="print the contract", due_at=None,
                          attributes={"trigger": trigger, "context": {"type": "place"}})
    assert waiting_clause(rec) == f"Got it, I'll remind you to print the contract {said}."
    assert waiting_clause(SimpleNamespace(id=1, title="x", due_at=None, attributes={})) is None
