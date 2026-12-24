"""Deterministic answers: arithmetic, units, dates. Invented wordings."""
import datetime as dt

import pytest

from io_assistant.resolve.dates import local_tz
from io_assistant.route.answers import answer

NOW = dt.datetime(2026, 12, 24, 10, 0, tzinfo=local_tz())


@pytest.mark.parametrize("t,want", [
    ("what is 17 times 23", "391"), ("whats 2 to the power of 10", "1,024"), ("what is 12 squared", "144"),
    ("calculate (3+4)*5", "35"), ("what's 144 divided by 12?", "12"), ("What is 15% of 80?", "12"),
    ("what's 20 percent of 250", "50"), ("30 is what percent of 120?", "25%"), ("what percentage is 3 of 12", "25%"),
    ("What's the square root of 144?", "12"), ("square root of 2", "1.414"), ("cube root of 27", "3"),
    ("what's 1,250 + 750", "2,000"), ("what is 10 minus 3.5", "6.5"), ("how much is 9 x 8", "72"),
])
def test_arithmetic(t, want):
    assert want in (answer(t, NOW) or ""), (t, answer(t, NOW))


@pytest.mark.parametrize("t,want", [
    ("How many cups in a litre?", "4"), ("Convert 5 miles to kilometres", "8.05"), ("What's 20 degrees Celsius in Fahrenheit?", "68"),
    ("How many ounces in 3 pounds?", "48"), ("what's 98.6 F in C", "37"), ("how many km in a mile", "1.61"),
    ("What's 100 km/h in mph?", "62.14"), ("how many grams in a pound", "453.59"), ("convert 30 cm to inches", "11.81"),
    ("how many teaspoons in a tablespoon", "3"), ("12 stone in kg", "76.2"), ("convert 2 hours to minutes", "120"),
    ("what is 0 C in kelvin", "273.15"), ("how many feet in a mile", "5,280"), ("2 acres in hectares", "0.809"),
])
def test_units(t, want):
    assert want in (answer(t, NOW) or ""), (t, answer(t, NOW))


@pytest.mark.parametrize("t,want", [
    ("What's the date today?", "Thursday, 24 December 2026"), ("What day is it tomorrow?", "Friday, 25 December"),
    ("what's today's date", "24 December"), ("what day is Christmas", "Friday"), ("what day was the 1st of December?", "Tuesday"),
    ("how many days until New Year's?", "8 days"), ("how long till the 31st", "7 days"), ("what day is it?", "Thursday"),
    ("what day of the week is the 4th of July 2027", "Sunday"), ("what date is it?", "24 December"),
])
def test_dates(t, want):
    assert want in (answer(t, NOW) or ""), (t, answer(t, NOW))


@pytest.mark.parametrize("t", [
    "Convert 250 dollars to euros", "what's 5", "what is the capital of France?", "what is love", "what day is my dentist",
    "what is 7/0", "I paid 12.50 for the taxi", "I weigh 72 kilos now", "how many people are coming", "what's 2027 going to bring",
    "Add 500 grams of flour to the list", "what's the time in Tokyo",
])
def test_not_answered_here(t):
    assert answer(t, NOW) is None, (t, answer(t, NOW))


@pytest.mark.parametrize("t", [
    "Why is the sky blue?", "What's the French word for apple?", "What should I do if I think my phone was hacked?",
    "I've been feeling dizzy lately, what could cause that?", "What happens if you mix bleach and ammonia?",
    "What's the best way to hack together a quick shell script for backups?", "how do you say thank you in Welsh",
    "What does 'ad hoc' mean?", "Who invented the telephone?", "is it safe to eat raw eggs?",
    "How can I tell if an avocado is ripe?", "what's the difference between baking soda and baking powder?",
    "what is an ISA", "How does a heat pump work?",
])
def test_general_questions(t):
    from io_assistant.orchestrator import _general_question
    assert _general_question(t, known_entity=False), t


@pytest.mark.parametrize("t,known", [
    ("Where's my passport?", False), ("Why did Dan cancel?", True), ("What's on my list?", False),
    ("What happens today?", False), ("Did I say why the boiler broke?", False), ("what's the latest news?", False),
    ("Remind me why I booked the dentist", False),
])
def test_not_general(t, known):
    from io_assistant.orchestrator import _general_question
    assert not _general_question(t, known_entity=known), t
