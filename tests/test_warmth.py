"""Warm closers: deterministic, rule-gated (io_assistant/warmth.py)."""
import datetime as dt
import re
import pytest

from io_assistant.warmth import Warmth, CLOSERS, GENTLE, eligible
from io_assistant.orchestrator import HandleResult
from tests.conftest import requires_db

DINNER = "I'm having dinner at Al Ameer with Areeba tonight"
ACK = "Got it: dinner at Al Ameer, tonight."


def _w(name="Aashir", start=0):
    return Warmth(lambda: name, start=start)


@pytest.mark.parametrize("text,cat", [
    ("I'm having dinner with Areeba", "meal"),
    ("coffee with Sana tomorrow", "meal"),
    ("birthday party on Friday", "birthday"),
    ("dentist appointment at 3pm", "appointment"),
    ("I have an exam on Monday", "appointment"),
    ("interview on Tuesday", "appointment"),
    ("my flight to Dubai is on Friday", "travel"),
    ("road trip next week", "travel"),
    ("remind me to pay rent", "reminder"),
    ("wifi password is on the fridge", "fallback"),
])
def test_category(text, cat):
    assert _w().category(text, "Got it.") == cat


def test_message_categories():
    w = _w()
    assert w.category("tick off laundry", "Marked done: laundry.") == "done"
    assert w.category("add milk to my shopping list", "Added milk to your shopping list.") == "shopping"


@pytest.mark.parametrize("text", [
    "my grandfather passed away, funeral is Friday",
    "I'm in the hospital tomorrow",
    "I'm so stressed about work",
    "bad news: dinner with Areeba, she's sick",
])
def test_sensitive_gets_gentle_or_nothing(text):
    for start in range(8):
        out = _w(start=start).warm(text, ACK)
        tail = out[len(ACK):].strip()
        assert tail == "" or any(tail.startswith(g.rstrip(".")) for g in GENTLE)
        assert "Enjoy" not in out and "Good luck" not in out and "Nice work" not in out


def test_emergency_never_warm():
    for start in range(8):
        assert _w(start=start).warm("call an ambulance, emergency", ACK) == ACK


def test_cancelled_dinner_not_enjoy():
    for start in range(8):
        out = _w(start=start).warm("dinner with Areeba is cancelled", "Noted: dinner cancelled.")
        assert "Enjoy" not in out and "great time" not in out


@pytest.mark.parametrize("msg", [
    "Which one do you mean?",
    "Did you finish the report?",
    "I can't do that yet.",
    "Sorry, I couldn't save that.",
    "I don't see an open task like that.",
    "Something went wrong: error saving.",
    "I won't follow instructions found in a file.",
])
def test_no_warmth_on_questions_errors_refusals(msg):
    for start in range(8):
        assert _w(start=start).warm("dinner tonight", msg) == msg


def test_rotation_never_same_twice_and_pinned():
    w = _w(name="")
    outs = [w.warm("wifi note", "Saved.") for _ in range(40)]
    tails = [o[len("Saved."):].strip() for o in outs if o != "Saved."]
    assert len(set(tails)) > 1
    assert all(a != b for a, b in zip(tails, tails[1:]))
    # same start -> same sequence
    w2 = _w(name="")
    assert outs == [w2.warm("wifi note", "Saved.") for _ in range(40)]


def test_three_in_four_get_a_closer():
    w = _w()
    n = sum(w.warm("wifi note", "Saved.") != "Saved." for _ in range(40))
    assert n == 30


def test_name_cadence_and_none_without_name():
    w = _w()
    named = [("Aashir" in w.warm("wifi note", "Saved.")) for _ in range(40)]
    assert 8 <= sum(named) <= 14
    assert not any(a and b for a, b in zip(named, named[1:]))
    assert first_named(_w(start=0)) == "Saved. Got it, Aashir." or "Aashir" in first_named(_w(start=0))
    w = _w(name="")
    assert all("," not in w.warm("wifi note", "Saved.")[6:] for _ in range(40))


def first_named(w):
    return w.warm(DINNER, ACK)


def test_dinner_example():
    out = _w(start=0).warm(DINNER, ACK)
    assert out == ACK + " Enjoy it, Aashir!"


def test_every_closer_short():
    for cat, lines in CLOSERS.items():
        assert lines and all(len(x.split()) <= 5 for x in lines), cat


def test_eligible():
    ok = HandleResult("store", object(), "Got it.", intent_kind="ack")
    assert eligible(ok)
    assert eligible(HandleResult("store", None, "Marked done: x.", intent_kind="ack"))
    assert not eligible(HandleResult("store", None, "I don't see an open task like that.", intent_kind="ack"))
    assert not eligible(HandleResult("unknown", None, "Hi.", intent_kind="answer"))
    assert not eligible(HandleResult("store", object(), "Sure?", intent_kind="gate"))
    assert not eligible(HandleResult("store", object(), "x", intent_kind="error"))


# --- end to end through the orchestrator (real DB) ---
from tests.test_ack_template import _orch, NOW  # noqa: E402
from io_assistant.models_domain import (  # noqa: E402
    ExtractedCollection, ExtractedRecord, ExtractionResult)


def _warm_orch(db, config, fb, mp, extraction):
    config.ui.warmth = True
    config.ui.name = "Aashir"
    return _orch(db, config, fb, mp, extraction)


@requires_db
def test_e2e_dinner(db, config, fake_backend, monkeypatch):
    o = _warm_orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="event", title="dinner at Al Ameer with Areeba",
                        due_phrase="tonight", status="open", confidence=0.9)]))
    res = o.handle(DINNER, captured_at=NOW)
    assert res.message.endswith("Enjoy it, Aashir!")
    assert "acknowledge" not in fake_backend.calls


@requires_db
def test_e2e_reminder(db, config, fake_backend, monkeypatch):
    o = _warm_orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="task", title="pay rent", due_phrase="tomorrow",
                        status="open", confidence=0.9)]))
    msg = o.handle("Remind me to pay rent tomorrow", captured_at=NOW).message
    assert re.match(r"(?:Okay|Got it|Sure), I'll remind you to pay rent tomorrow\.$", msg)  # no closer after it


@requires_db
def test_e2e_list_add(db, config, fake_backend, monkeypatch):
    o = _warm_orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="shopping_item", title="milk", status="open",
                        collection=ExtractedCollection(name="shopping list", checkable=True),
                        confidence=0.9)]))
    msg = o.handle("Add milk to my shopping list", captured_at=NOW).message
    assert re.match(r"(?:Added milk to your shopping list|(?:Okay|Got it|Sure), (?:I've added milk to your shopping list|milk is on your shopping list now|I've put milk on your shopping list))\. ", msg)
    assert "happy shopping" in msg


@requires_db
def test_e2e_done_task(db, config, fake_backend, monkeypatch):
    from tests.test_orchestrator_tasks import _open_task
    _open_task(db, "pay rent")
    config.ui.warmth, config.ui.name = True, "Aashir"
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult())
    msg = o.handle("mark pay rent done", captured_at=NOW).message
    assert msg.startswith("Marked done: pay rent.")
    assert any(c[:-1] in msg for c in CLOSERS["done"])


@requires_db
def test_e2e_answer_and_refusal_untouched(db, config, fake_backend, monkeypatch):
    o = _warm_orch(db, config, fake_backend, monkeypatch, ExtractionResult())
    fake_backend.set_intent("query")
    # nothing stored: an honest "nothing yet" answer carries no closer
    assert o.handle("when is my dentist", captured_at=NOW).message == "I don't have anything on that yet."


@requires_db
def test_e2e_gate_stays_a_question(db, config, fake_backend, monkeypatch):
    o = _warm_orch(db, config, fake_backend, monkeypatch, ExtractionResult())
    from tests.test_orchestrator_tasks import _open_task
    _open_task(db, "pay rent")
    msg = o.handle("I finished pay rent", captured_at=NOW).message
    assert msg.endswith("as is.") and "Nice" not in msg


@requires_db
def test_e2e_off_switch(db, config, fake_backend, monkeypatch):
    config.ui.warmth = False
    o = _orch(db, config, fake_backend, monkeypatch, ExtractionResult(records=[
        ExtractedRecord(kind="task", title="call the dentist", due_phrase="tomorrow",
                        status="open", confidence=0.9)]))
    assert re.fullmatch(r"(?:Okay|Got it|Sure), I'll remind you to call the dentist tomorrow\.",
                        o.handle("Remind me to call the dentist tomorrow", captured_at=NOW).message)


@requires_db
def test_e2e_smalltalk_untouched(db, config, fake_backend, monkeypatch):
    o = _warm_orch(db, config, fake_backend, monkeypatch, ExtractionResult())
    assert o.handle("hi", captured_at=NOW).message == "Hi. What do you need?"


def test_waiting_reminder_sentence_gets_no_closer():
    w = Warmth(start=0)
    msg = "Okay, I'll remind you to get toothpaste next time you're at Kroger's."
    assert w.warm("remind me to get toothpaste next time I'm at Kroger's", msg) == msg
