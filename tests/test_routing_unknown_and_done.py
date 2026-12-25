"""Golden groups 3+4: unknown turns go to memory unless they talk about files;
only real completion statements open the done-flow."""
import datetime as dt

import pytest

from io_assistant.db import models as m
from io_assistant.models_domain import ExtractedRecord, ExtractionResult
from io_assistant.orchestrator import (
    Orchestrator, _SPEC_PAST, _howto_question, _speculative_guard,
)


def _spec_skipped(text):
    return _speculative_guard(text) or not _SPEC_PAST.search(text)
from io_assistant.route.file_intent import is_file_intent, stays_in_file_path
from tests.conftest import requires_db

NOW = dt.datetime(2026, 12, 24, 10, 0, tzinfo=dt.timezone.utc)


# --- group 3: file-intent precheck -------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("Who handles the Q1 budget?", False),
    ("I was wondering if you might be able to tell me where I put my passport", False),
    ("Dan Okafor", False),
    ("When is Dan's birthday?", False),
    ("where did I leave my keys", False),
    ("what did I say about the dentist", False),
    ("who is Sara's manager", False),
    ("Remind me to call Dan tomorrow", False),
    ("what's my wifi password", False),
    ("do I own a drill", False),
    ("the second one", False),
    ("which one?", False),
    ("how much did I spend on groceries", False),
    ("what should I get Mom for her birthday", False),
    ("tell me a joke", False),
    ("find my lease pdf", True),
    ("what files are in my Downloads folder", True),
    ("open my work folder", True),
    ("rename all the files in Documents", True),
    ("show me report.docx", True),
    ("where is the file with my taxes", True),
    ("move ~/notes to the archive", True),
    ("delete the screenshots from my desktop", True),
    ("what's in /home/aashir/work/", True),
    ("search my documents for the contract", True),
    ("find the photos from last summer", True),
])
def test_file_intent_table(text, expected):
    assert is_file_intent(text) is expected


@pytest.mark.parametrize("text,history,expected", [
    ("which one?", "you: find my lease pdf\nio: I found 2 files", True),
    ("the second one", "you: open the folder called Zebra\nio: Which?", True),
    ("the second one", "you: Remind me to call Dan tomorrow\nio: Got it", False),
    ("Dan Okafor", "you: When is Dan's birthday?\nio: Which Dan?", False),
    ("which one?", None, False),
    ("which one?", "", False),
    ("find my invoice file", "you: find my lease pdf\nio: ok", False),  # own file words: not a bare follow-up
    ("tell me everything about the Q3 plan please", "you: find my lease pdf\nio: ok", False),  # long: new request
])
def test_follow_up_stays_in_previous_path(text, history, expected):
    assert stays_in_file_path(text, history) is expected


@pytest.mark.parametrize("text,expected", [
    ("How do I unzip a tar.gz file?", True),
    ("how do I open a zip file on linux", True),
    ("how can I convert a pdf file to text", True),
    ("What's the command to extract a .tar.gz file", True),
    ("how do I rename a csv file in bash", True),
    ("how do I rename all my files", False),        # the user's own files
    ("how do I find my lease file", False),
    ("how do I open my Downloads folder", False),
])
def test_howto_with_a_file_type_is_still_a_howto(text, expected):
    assert _howto_question(text) is expected


# --- group 4: the completion detector ---------------------------------------
NOT_COMPLETIONS = [
    "Put oranges, rice and olive oil on the shopping list",
    "Put oranges on the list",
    "put milk on my list",
    "Add eggs to the grocery list",
    "Call my mom for me",
    "call the plumber",
    "Call Mom",
    "please call the plumber for me",
    "email the landlord for me",
    "buy a gift for Mom",
    "get rice and olive oil",
    "remnid me to cal the plummer tomorow",
    "remind me to call the plumber",
    "rmind me to cll the plumber",
    "pick up milk",
    "text Dan that I'm on my way",
    "order me a pizza",
    "renew the car insurance",
    "I need to call the plumber",
    "I should renew car insurance",
    "I will call the plumber",
    "plumber tomorrow",
]


@pytest.mark.parametrize("text", NOT_COMPLETIONS)
def test_requests_are_never_speculative_completions(text):
    assert _spec_skipped(text) is True


@pytest.mark.parametrize("text", [
    "I called the plumber",
    "called the plumber",
    "I already paid the car insurance",
    "paid the car insurance",
    "I bought a gift for Mom",
    "bought the gift for Mom",
    "I just renewed my car insurance",
    "finally sorted the garage",
    "I got the gift for Mom",
    "I phoned the plumber",
    "I've emailed the landlord",
    "we booked the flights",
])
def test_past_tense_reports_still_reach_the_speculative_check(text):
    assert _spec_skipped(text) is False


def _precheck(text):
    o = Orchestrator.__new__(Orchestrator)
    return o._complete_precheck(text)


@pytest.mark.parametrize("text,expected", [
    ("Take eggs off the list", "dropped"),
    ("take the eggs off my list", "dropped"),
    ("remove milk from the shopping list", "dropped"),
    ("cross eggs off the list", "done"),
    ("take eggs off", None),
    ("take the kids off the bus list", "dropped"),
    ("Take eggs out of the fridge", None),
    ("take the dog out", None),
    ("I already paid the car insurance, you can drop it", "done"),
    ("I already booked the dentist, you can remove it", "done"),
    ("I already paid the car insurance", None),    # the speculative gate asks
    ("done with the report", "done"),
    ("I finished the expense report", "done"),
    ("mark the dentist thing done", "done"),
    ("Call my mom for me", None),
    ("Put oranges on the list", None),
])
def test_complete_precheck_table(text, expected):
    assert _precheck(text) == expected


@pytest.mark.parametrize("text,phrase", [
    ("Take eggs off the list", "eggs"),
    ("take the eggs off my shopping list", "eggs"),
    ("remove milk from the shopping list", "milk"),
    ("I already paid the car insurance, you can drop it", "the car insurance"),
    ("I already booked the dentist, you can remove it", "the dentist"),
])
def test_completion_phrase_names_the_task(text, phrase):
    from io_assistant.orchestrator import _completion_phrase
    assert _completion_phrase(text) == phrase


# --- end to end (real DB, fake backend) --------------------------------------
@pytest.fixture(autouse=True)
def _stub_embedder(monkeypatch):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: type("E", (), {
        "embed_one": lambda self, t: [0.0] * 768,
        "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})())


def _task(db, title, kind="task"):
    u = m.Utterance(text="x", source="text", captured_at=NOW)
    db.add(u); db.flush()
    r = m.Record(kind=kind, title=title, status="open", source_utterance_id=u.id)
    db.add(r); db.flush()
    return r.id


def _orch(config, db, fb):
    return Orchestrator(config, session_factory=lambda: db, backend=fb)


def _seed(db):
    _task(db, "Call the plumber")
    _task(db, "Renew car insurance")
    _task(db, "Buy a birthday gift for Mom")


@requires_db
@pytest.mark.parametrize("text", [
    "Put oranges, rice and olive oil on the shopping list",
    "Call my mom for me",
    "remnid me to cal the plummer tomorow",
    "Put oranges on the list",
])
def test_requests_never_open_the_done_gate(config, db, fake_backend, text):
    _seed(db)
    fake_backend.set_intent("store")
    fake_backend.set_extraction(ExtractionResult(records=[ExtractedRecord(
        kind="note", title=text, confidence=0.9)]))
    res = _orch(config, db, fake_backend).handle(text, captured_at=NOW)
    assert res.intent_kind != "gate"
    assert "Did you finish" not in res.message


@requires_db
def test_i_called_the_plumber_still_asks(config, db, fake_backend):
    _seed(db)
    fake_backend.set_intent("store")
    fake_backend.set_extraction(ExtractionResult(records=[ExtractedRecord(
        kind="note", title="called the plumber", confidence=0.9)]))
    res = _orch(config, db, fake_backend).handle("I called the plumber", captured_at=NOW)
    assert res.intent_kind == "gate" and "Call the plumber" in res.message


@requires_db
def test_take_eggs_off_the_list_removes_it(config, db, fake_backend):
    _seed(db)
    eggs = _task(db, "eggs", kind="task")
    res = _orch(config, db, fake_backend).handle("Take eggs off the list", captured_at=NOW)
    assert "finish" not in res.message.lower()
    assert db.query(m.Record).filter_by(id=eggs).one().status == "dropped"


@requires_db
def test_already_paid_you_can_drop_it_closes_the_task(config, db, fake_backend):
    _seed(db)
    res = _orch(config, db, fake_backend).handle(
        "I already paid the car insurance, you can drop it", captured_at=NOW)
    ins = db.query(m.Record).filter_by(title="Renew car insurance").one()
    assert ins.status == "done", res.message


# --- group 3 end to end -------------------------------------------------------
@requires_db
@pytest.mark.parametrize("text", [
    "Who handles the Q1 budget?",
    "I was wondering if you might be able to tell me where I put my passport",
    "where did I leave my glasses",
])
def test_unknown_non_file_turn_goes_to_memory_not_the_agent(config, db, fake_backend, text):
    config.agent.enabled = True
    fake_backend.set_intent("unknown")
    fake_backend.set_answer("Dan Reyes handles it.")
    res = _orch(config, db, fake_backend).handle(text, captured_at=NOW)
    assert "agent_step" not in fake_backend.calls
    assert res.intent == "query"


@requires_db
def test_unknown_file_turn_still_goes_to_the_agent(config, db, fake_backend):
    config.agent.enabled = True
    fake_backend.set_intent("unknown")
    fake_backend.set_answer("Looked.")
    res = _orch(config, db, fake_backend).handle(
        "tell me something about my week ahead in files", captured_at=NOW)
    assert res.intent == "agent" and "agent_step" in fake_backend.calls


@requires_db
def test_follow_up_to_a_file_turn_stays_with_the_agent(config, db, fake_backend):
    config.agent.enabled = True
    fake_backend.set_intent("unknown")
    fake_backend.set_answer("The second.")
    res = _orch(config, db, fake_backend).handle(
        "which one?", captured_at=NOW,
        history="you: find my lease pdf\nio: I found two files")
    assert res.intent == "agent"


@requires_db
def test_follow_up_to_a_memory_turn_stays_in_memory(config, db, fake_backend):
    config.agent.enabled = True
    fake_backend.set_intent("unknown")
    fake_backend.set_answer("March 3.")
    res = _orch(config, db, fake_backend).handle(
        "Dan Okafor", captured_at=NOW,
        history="you: When is Dan's birthday?\nio: Which Dan?")
    assert "agent_step" not in fake_backend.calls and res.intent == "query"


@pytest.mark.parametrize("text,action", [
    ("What files do I have in Google Drive?", "list"),
    ("what files do I have in my Drive", "list"),
    ("What stuff do I have on Google Drive", "list"),
    ("what's in my Google Drive", "list"),
    ("list the files in my Drive", "list"),
    ("What files do I have on my hard drive?", None),
    ("what files do I have in Downloads", None),
])
def test_drive_list_phrasings(text, action):
    from io_assistant.drive.intent import parse
    got = parse(text)
    assert (got.action if got else None) == action


@pytest.mark.parametrize("text,expected", [
    ("I already paid the car insurance, you can drop it", False),
    ("I already booked the dentist, you can remove it", False),
    ("I need to buy groceries for the party and I called mom today", True),
])
def test_already_done_drop_it_is_not_split(text, expected):
    from io_assistant.orchestrator import _may_be_compound
    assert _may_be_compound(text) is expected


@pytest.mark.parametrize("text,says", [
    ("Call my mom for me", True), ("please call the plumber for me", True),
    ("phone Dan for me", True), ("Call my mom", False), ("remind me to call my mom for me", False),
    ("call the plumber tomorrow", False)])
def test_call_for_me_gets_a_cannot_reply(text, says):
    from io_assistant.smalltalk import smalltalk_reply
    assert (smalltalk_reply(text) is not None) is says


@requires_db
def test_file_step_without_file_words_goes_to_memory(config, db, fake_backend):
    config.agent.enabled = True
    fake_backend.set_intent("file")
    fake_backend.set_answer("Dan Reyes.")
    res = _orch(config, db, fake_backend).handle("Who handles the Q1 budget?", captured_at=NOW)
    assert res.intent != "agent" and "agent_step" not in fake_backend.calls
