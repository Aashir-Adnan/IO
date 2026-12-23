import time

import pytest

from io_assistant.conversation.pending import (
    Candidate, PendingQuestion, match_answer)

DOCS = "/home/a/Documents/Work"
SRV = "/home/a/Projects/Work"


def _folders():
    return PendingQuestion(
        handler="open_folder", original="open my work folder", question="which?",
        candidates=[Candidate("1", f"Work ({DOCS})", {"path": DOCS}),
                    Candidate("2", f"Work ({SRV})", {"path": SRV})])


@pytest.mark.parametrize("text,idx", [
    ("2", 1), ("2.", 1), ("number 2", 1), ("#1", 0), ("the second one", 1),
    ("second", 1), ("the first", 0), ("first one please", 0), ("the last one", 1),
    ("the one in Projects", 1), ("Documents", 0), ("/home/a/Projects/Work", 1),
    ("open the second one", 1), ("2nd", 1), ("number one", 0),
])
def test_choice_answers(text, idx):
    a = match_answer(_folders(), text)
    assert a is not None and a.kind == "choice" and a.index == idx, (text, a)


@pytest.mark.parametrize("text", [
    "what's the weather today", "remind me to call Sana tomorrow",
    "open my downloads folder", "3", "the third one", "yes", "thanks a lot for that",
    "i had lunch with Dan at the work cafeteria on friday afternoon",
])
def test_not_an_answer(text):
    assert match_answer(_folders(), text) is None


def test_ambiguous_fragment():
    pq = PendingQuestion("open_folder", "x", "which?", [
        Candidate("1", "Work (/a/Documents/Work)", {"path": "/a/Documents/Work"}),
        Candidate("2", "Work (/a/Documents/Work2)", {"path": "/a/Documents/Work2"})])
    a = match_answer(pq, "documents")
    assert a.kind == "ambiguous" and a.options == [0, 1]


def test_yes_no():
    pq = PendingQuestion("confirm", "send it", "Send?", yes_no=True)
    assert match_answer(pq, "yes please").kind == "yes"
    assert match_answer(pq, "Yep").kind == "yes"
    assert match_answer(pq, "no, don't").kind == "no"
    assert match_answer(pq, "what time is it") is None


def test_single_candidate_that_one():
    pq = PendingQuestion("person", "x", "Dan Smith?",
                         [Candidate("5", "Dan Smith", {"id": 5})])
    assert match_answer(pq, "that one").index == 0
    assert match_answer(pq, "yes").index == 0
    assert match_answer(pq, "no").kind == "no"


def test_expiry_and_roundtrip():
    pq = _folders()
    assert not pq.expired()
    pq.asked_at = time.time() - 601
    assert pq.expired()
    pq2 = PendingQuestion.from_json(_folders().to_json())
    assert pq2.candidates[1].value["path"] == SRV
    pq3 = _folders()
    pq3.turns = 4
    assert pq3.expired()
