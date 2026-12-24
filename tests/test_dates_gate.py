"""Date + repeat phrases that must store directly instead of tripping the confirm gate
(golden failure group 1, 2026-12-24)."""
import datetime as dt

import pytest

from io_assistant.resolve.dates import ground, is_someday_phrase, to_rrule

NOW = dt.datetime(2026, 12, 24, 10, 0, tzinfo=dt.timezone.utc)  # Thursday


@pytest.mark.parametrize("phrase,rule", [
    ("every morning", "FREQ=DAILY"),
    ("every Sunday evening", "FREQ=WEEKLY;BYDAY=SU"),
    ("every weekday at 9", "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"),
    ("at 8 every day", "FREQ=DAILY"),
    ("each day", "FREQ=DAILY"),
    ("every night at 10pm", "FREQ=DAILY"),
    ("every other Tuesday", "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU"),
    ("every second week", "FREQ=WEEKLY;INTERVAL=2"),
    ("every 3 days", "FREQ=DAILY;INTERVAL=3"),
    ("every two weeks", "FREQ=WEEKLY;INTERVAL=2"),
    ("yearly on March 3rd", "FREQ=YEARLY;BYMONTH=3;BYMONTHDAY=3"),
    ("every March 3rd", "FREQ=YEARLY;BYMONTH=3;BYMONTHDAY=3"),
    ("on the 1st of every month", "FREQ=MONTHLY;BYMONTHDAY=1"),
    ("first of every month", "FREQ=MONTHLY;BYMONTHDAY=1"),
    ("last day of the month", None),   # a date, not a repeat, unless it says every
    ("first of the month", None),      # ambiguous: the gate asks
    ("the 15th of each month", "FREQ=MONTHLY;BYMONTHDAY=15"),
    ("last day of every month", "FREQ=MONTHLY;BYMONTHDAY=-1"),
    ("every Monday and Thursday", "FREQ=WEEKLY;BYDAY=MO,TH"),
    ("every weekend", "FREQ=WEEKLY;BYDAY=SA,SU"),
    ("every Friday", "FREQ=WEEKLY;BYDAY=FR"),
    ("fridays", "FREQ=WEEKLY;BYDAY=FR"),
    ("every wekday", None),          # typo: ask rather than guess
    ("twice a week", None),          # which days? genuinely ambiguous
    ("tomorrow", None),
])
def test_rrule(phrase, rule):
    assert to_rrule(phrase) == rule


@pytest.mark.parametrize("phrase,day", [
    ("on the last day of the month", (2026, 12, 31)),
    ("last day of next month", (2027, 1, 31)),
    ("end of the month", (2026, 12, 31)),
    ("New Year's Eve", (2026, 12, 31)),
    ("noon on New Year's Eve", (2026, 12, 31)),
    ("Christmas", (2026, 12, 25)),
    ("Christmas Eve", (2026, 12, 24)),
    ("New Year's Day", (2027, 1, 1)),
    ("mañana", (2026, 12, 25)),
    ("manana", (2026, 12, 25)),
    ("demain", (2026, 12, 25)),
    ("kal", (2026, 12, 25)),
    ("hoy", (2026, 12, 24)),
    ("in two weeks", (2027, 1, 7)),
    ("next Friday", (2026, 12, 25)),
    ("this Friday", (2026, 12, 25)),
    ("tomorrow morning", (2026, 12, 25)),
    ("tonight", (2026, 12, 24)),
    ("at 7 tomorrow", (2026, 12, 25)),
])
def test_ground(phrase, day):
    r = ground(phrase, NOW)
    assert r.ok and r.value.date() == dt.date(*day), (phrase, r)


def test_kal_in_past_tense_is_yesterday():
    assert ground("kal", NOW, past=True).value.date() == dt.date(2026, 12, 23)


@pytest.mark.parametrize("phrase", [
    "next time I go for groceries", "when I get home", "when I get back from work",
])
def test_event_conditions_have_no_date(phrase):
    assert is_someday_phrase(phrase)
    r = ground(phrase, NOW)
    assert r.ok and r.value is None



@pytest.mark.parametrize("utt,rule", [
    ("Remind me yearly on March 3rd to send Dan a card", "FREQ=YEARLY;BYMONTH=3;BYMONTHDAY=3"),
    ("Every other Tuesday I take the bins out, remind me", "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU"),
    ("remind me to take pills at 8 every day", "FREQ=DAILY"),
])
def test_recover_recurrence(utt, rule):
    from io_assistant.resolve.dates import recover_recurrence
    assert to_rrule(recover_recurrence(utt)) == rule


def test_no_recurrence_in_plain_dates():
    from io_assistant.resolve.dates import recover_recurrence
    assert recover_recurrence("Remind me tomorrow to call Dan") is None


@pytest.mark.parametrize("utt,found", [
    ("Remind me on the last day of the month to pay rent", "last day of the month"),
    ("Recuérdame comprar leche mañana", "mañana"),
    ("Remind me at noon on New Year's Eve to buy sparklers", "noon on New Year's Eve"),
])
def test_recover_phrase_new_tokens(utt, found):
    from io_assistant.resolve.dates import recover_phrase
    assert found in (recover_phrase(utt, None) or "")
