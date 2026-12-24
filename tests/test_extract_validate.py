"""Deterministic post-extraction check: a record is an open task only when the
utterance carries a to-do cue. Inputs mirror what local qwen3 4B produced."""
import pytest

from io_assistant.extract.validate import (
    enforce_task_cues,
    has_todo_cue,
    is_past_statement,
)
from io_assistant.models_domain import (
    ExtractedCollection,
    ExtractedRecord,
    ExtractionResult,
)


def _one(kind="task", title="x", **kw):
    kw.setdefault("confidence", 0.9)
    return ExtractionResult(records=[ExtractedRecord(kind=kind, title=title, **kw)])


def _check(text, res, list_kinds=frozenset()):
    return enforce_task_cues(res, text, list_kinds=set(list_kinds)).records[0]


# --- facts and events the model filed as tasks --------------------------------

def test_hobby_fact_is_not_a_task():
    r = _check("Sam is on my team; he plays guitar",
               _one("task", "play guitar", status="open", due_phrase="today",
                    people=["Sam"]))
    assert r.kind == "note"
    assert r.status is None
    assert r.due_phrase is None and r.when_phrase is None
    assert r.people == ["Sam"]


def test_lent_camera_is_a_past_event():
    r = _check("I lent my camera to Sam",
               _one("task", "lend camera to Sam", status="open", people=["Sam"],
                    items=["camera"]))
    assert r.kind == "event"
    assert r.status is None and r.due_phrase is None


def test_lent_camera_last_weekend_keeps_its_stated_date():
    r = _check("I lent my camera to Sam last weekend",
               _one("task", "lend camera", status="open", due_phrase="last weekend"))
    assert r.kind == "event" and r.status is None
    assert r.due_phrase is None
    assert r.when_phrase == "last weekend"


def test_finished_book_is_an_event_not_a_done_task():
    r = _check("I finished reading Project Hail Mary",
               _one("task", "read Project Hail Mary", status="done"))
    assert r.kind == "event"
    assert r.status is None


@pytest.mark.parametrize("text,kind,title", [
    ("Maya works at the city library", "job", "works at the city library"),
    ("Sam lives in Lahore", "residence", "lives in Lahore"),
    ("Spent 40 dollars on groceries", "expense", "groceries"),
])
def test_coined_fact_kinds_lose_open_status(text, kind, title):
    r = _check(text, _one(kind, title, status="open", due_phrase="today"))
    assert r.kind == kind          # a coined, non-task kind keeps its slug
    assert r.status is None
    assert r.due_phrase is None


def test_unstated_today_is_never_kept_on_a_fact():
    r = _check("Sam plays guitar", _one("note", "Sam plays guitar", when_phrase="today"))
    assert r.when_phrase is None


def test_stated_date_on_a_fact_is_kept():
    r = _check("Maya's birthday is March 3rd",
               _one("task", "Maya's birthday", status="open", due_phrase="March 3rd"))
    assert r.kind == "note" and r.status is None
    assert r.when_phrase == "March 3rd" and r.due_phrase is None


# --- true tasks stay tasks ----------------------------------------------------

@pytest.mark.parametrize("text", [
    "Remind me to call the dentist",
    "I need to renew my passport",
    "I have to submit the report",
    "Add a task to clean the garage",
    "Don't forget to water the plants",
    "I must pay rent",
    "I should email Ali",
    "Buy milk",
    "Please call Mum",
    "Pick up the dry cleaning tomorrow",
    "Dentist appointment next Tuesday",
    "Mum asked me to pick up groceries",
    "todo: fix the bike",
    "I forgot to call Sam, remind me tonight",
])
def test_true_tasks_stay_open(text):
    r = _check(text, _one("task", "do it", status="open"))
    assert r.kind == "task"
    assert r.status == "open"


def test_recurring_chore_stays_a_chore():
    r = _check("I take the trash out every Monday",
               _one("chore", "take the trash out", status="open",
                    recurrence_phrase="every Monday"))
    assert r.kind == "chore" and r.status == "open"
    assert r.recurrence_phrase == "every Monday"


def test_task_keeps_stated_due_phrase_but_not_an_invented_one():
    kept = _check("Call Ali tomorrow", _one("task", "call Ali", status="open",
                                            due_phrase="tomorrow"))
    assert kept.due_phrase == "tomorrow"
    dropped = _check("I need to call Ali", _one("task", "call Ali", status="open",
                                                due_phrase="today"))
    assert dropped.status == "open" and dropped.due_phrase is None


def test_list_items_are_left_alone():
    coll = ExtractedCollection(name="watchlist", item_noun="movie",
                               synonyms=["movies to watch"], checkable=True)
    r = _check("Dune Part Two is a movie I want to watch",
               _one("watchlist", "Dune Part Two", status="open", collection=coll))
    assert r.status == "open"
    r2 = _check("Project Hail Mary, finished it",
                _one("reading_list", "Project Hail Mary", status="done"),
                list_kinds={"reading_list"})
    assert r2.status == "done" and r2.kind == "reading_list"


def test_events_untouched():
    r = _check("I had lunch with Ali", _one("event", "lunch with Ali", when_phrase="today"))
    assert r.kind == "event" and r.when_phrase == "today" and r.status is None


# --- the cue helpers ----------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("remind me to stretch", True),
    ("I need to call Sam", True),
    ("Sam plays guitar", False),
    ("I lent my camera to Sam", False),
    ("Sam needs a lift", False),
    ("I'll call him on Friday", True),
    ("I play football every Sunday", True),
    ("I finished reading Project Hail Mary", False),
    # naming it a task is a cue (merge with the speculative-complete fix)
    ("note a task: call mum about christmas", True),
    ("task: book flights", True),
    ("create a reminder for the vet", True),
    ("make a to-do for the boiler", True),
    ("I finished the task Ali gave me", False),
])
def test_has_todo_cue(text, expected):
    assert has_todo_cue(text) is expected


@pytest.mark.parametrize("text,expected", [
    ("I lent my camera to Sam", True),
    ("I finished reading Project Hail Mary", True),
    ("We went hiking last weekend", True),
    ("Saw Ali yesterday", True),
    ("I need to call Sam", False),
    ("Sam plays guitar", False),
    ("Maya just started a new job", True),
])
def test_is_past_statement(text, expected):
    assert is_past_statement(text) is expected


def test_past_fact_never_keeps_a_due_date():
    r = _check("I lent my camera to Sam last weekend",
               _one("note", "lent camera to Sam", when_phrase="last weekend",
                    due_phrase="last weekend"))
    assert r.due_phrase is None and r.when_phrase == "last weekend"
    r2 = _check("I lent my camera to Sam last weekend",
                _one("note", "lent camera to Sam", due_phrase="last weekend"))
    assert r2.due_phrase is None and r2.when_phrase == "last weekend"


def test_foreign_remind_verbs_are_todo_cues():
    from io_assistant.extract.validate import has_todo_cue
    for u in ("Recuérdame comprar leche mañana", "Rappelle-moi d'appeler maman demain",
              "mujhe kal doctor ko call karna hai yaad dilana"):
        assert has_todo_cue(u), u
