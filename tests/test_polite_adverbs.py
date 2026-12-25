"""A polite ask with an adverb ("could you possibly remind me ...") is still a
request to write, never a question to answer from memory."""
import pytest

from io_assistant.orchestrator import _is_question_turn
from io_assistant.route.reminder import is_reminder_request


@pytest.mark.parametrize("text", [
    "Could you possibly remind me to ring the council tomorrow morning if that's not too much trouble",
    "could you possibly remind me to water the plants?",
    "Can you just remind me to call Dan at 5?",
    "Would you kindly remind me to pay the rent on Friday?",
    "will you maybe remind me to take the bins out tonight",
    "Could you perhaps remind me about the vet on Monday?",
    "can you please just remind me to stretch at 3",
    "Could you possibly add milk to my list?",
    "Can you just put the dentist on Tuesday?",
    "Would you kindly note that the boiler was serviced?",
])
def test_polite_adverb_asks_are_not_questions(text):
    assert not _is_question_turn(text), text


@pytest.mark.parametrize("text", [
    "Could you possibly remind me to ring the council tomorrow morning if that's not too much trouble",
    "can you just remind me to call Dan at 5",
    "Would you kindly remind me to pay the rent on Friday?",
    "could you perhaps remind me to stretch at 3",
])
def test_polite_adverb_reminders(text):
    assert is_reminder_request(text)


@pytest.mark.parametrize("text", [
    "Could you possibly tell me when Dan's birthday is?",
    "Can you just check what's on my list?",
    "could you remind me what Dan's address is?",
])
def test_polite_questions_stay_questions(text):
    assert _is_question_turn(text), text


@pytest.mark.parametrize("text,own", [
    ("What's on next Monday?", True),
    ("whats on tomorrow", True),
    ("What is happening on Friday?", True),
    ("Anything due this week?", True),
    ("is anything planned for the weekend?", True),
    ("what's coming up?", True),
    ("What else is on today?", True),
    ("What's scheduled for the 3rd?", True),
    ("What's the capital of Peru?", False),
    ("Why is the sky blue?", False),
    ("What's a good name for a cat?", False),
])
def test_schedule_questions_are_own_data(text, own):
    from io_assistant.orchestrator import _SCHEDULE_Q
    assert bool(_SCHEDULE_Q.search(text)) == own
