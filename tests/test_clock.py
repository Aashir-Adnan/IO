"""Time-zone answers: Python + zoneinfo only. Invented wordings."""
import datetime as dt
import re

import pytest

from io_assistant.route.clock import tz_answer
from zoneinfo import ZoneInfo

NOW = dt.datetime(2026, 12, 24, 10, 0, tzinfo=ZoneInfo("America/Detroit"))   # pinned: the machine's own zone must not matter; Detroit, 15:00 UTC


@pytest.mark.parametrize("q,want", [
    ("What time is it in Tokyo?", r"12 am|12:00 am"),             # 00:00 JST on the 25th
    ("what's the time in London right now", r"3 pm"),
    ("time in Mumbai", r"8:30 pm"),
    ("What time is it in New York now?", r"10 am"),
    ("current time in sydney?", r"2 am"),
    ("What time is it in Tokyo right now if it's 10 here in London?", r"7 pm"),
    ("what time is it in LA if it's 9am in Berlin", r"12 am"),
    ("Convert 3pm EST to PST", r"12 pm"),
    ("convert 9:30am PST to IST", r"11 pm"),
    ("What is 3pm London time in New York?", r"10 am"),
    ("What time is midnight in Dubai in London time?", r"8 pm"),
    ("what's 5pm Paris time in Singapore", r"12 am"),
    ("noon in Chicago in Tokyo time", r"3 am"),
    ("What's the time difference between New York and Los Angeles?", r"3 hours ahead"),
    ("time difference between London and Paris", r"1 hour behind"),
    ("time difference between Delhi and London?", r"5\.5 hours ahead"),
    ("How many hours ahead is Tokyo?", r"14 hours ahead"),
    ("how far behind is Hawaii of London", r"10 hours behind"),
    ("time difference between berlin and germany", r"same time"),
])
def test_answers(q, want):
    a = tz_answer(q, NOW)
    assert a is not None and re.search(want, a, re.I), (q, a)


@pytest.mark.parametrize("q,want", [
    ("What time is it?", "It's 10 am."),
    ("what's the time", "It's 10 am."),
    ("what time is it right now?", "It's 10 am."),
    ("Hey IO, what time is it", "It's 10 am."),
    ("current time", "It's 10 am."),
])
def test_local_time(q, want):
    assert tz_answer(q, NOW) == want


@pytest.mark.parametrize("q", ["what time is the dentist", "Remind me at 3pm to call Dan",
                               "What time is the meeting in London?", "convert 20 C to F",
                               "time to go home", "what time is it in Narnia", "When is my flight to Tokyo?"])
def test_not_tz_questions(q):
    assert tz_answer(q, NOW) is None
