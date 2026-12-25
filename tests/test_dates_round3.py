"""Round 3 date grammar: invented variants (not the golden prompts) for each
mechanism — typo/slang/foreign day words, ordinal + number words, nth weekday
of a month, "N units from X", "the day before X", holidays, clock phrases,
deadline words, recurrences and time zones. Clock: Thu 2026-12-24 10:00."""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from io_assistant.resolve.dates import ground, local_tz, to_rrule

NOW = dt.datetime(2026, 12, 24, 10, 0, tzinfo=local_tz())
D = dt.date


def day(phrase):
    r = ground(phrase, NOW)
    assert r.ok and r.value is not None, phrase
    return r.value.astimezone(NOW.tzinfo).date()


def at(phrase):
    r = ground(phrase, NOW)
    assert r.ok and r.value is not None, phrase
    v = r.value.astimezone(NOW.tzinfo)
    return v.date(), v.hour, v.minute


@pytest.mark.parametrize("p,want", [
    # slang / typo / foreign "tomorrow" + "today"
    ("tmrw", D(2026, 12, 25)), ("tmr", D(2026, 12, 25)), ("tmw", D(2026, 12, 25)), ("2morrow", D(2026, 12, 25)),
    ("2moro", D(2026, 12, 25)), ("tomoz", D(2026, 12, 25)), ("tomorow", D(2026, 12, 25)), ("tommorrow", D(2026, 12, 25)),
    ("morgen", D(2026, 12, 25)), ("domani", D(2026, 12, 25)), ("amanhã", D(2026, 12, 25)), ("jutro", D(2026, 12, 25)),
    ("yarın", D(2026, 12, 25)), ("zavtra", D(2026, 12, 25)), ("завтра", D(2026, 12, 25)), ("heute", D(2026, 12, 24)),
    ("oggi", D(2026, 12, 24)), ("2day", D(2026, 12, 24)), ("übermorgen", D(2026, 12, 26)),
    # weekday / month typos
    ("Mnday", D(2026, 12, 28)), ("mondya", D(2026, 12, 28)), ("tuseday", D(2026, 12, 29)), ("wendsday", D(2026, 12, 30)),
    ("fridya", D(2026, 12, 25)), ("satuday", D(2026, 12, 26)), ("sundy", D(2026, 12, 27)), ("tues", D(2026, 12, 29)),
    ("febuary 3", D(2027, 2, 3)), ("janury 10th", D(2027, 1, 10)),
    # ordinals and number words
    ("the first of January", D(2027, 1, 1)), ("first of january", D(2027, 1, 1)), ("january first", D(2027, 1, 1)),
    ("the 1st of January", D(2027, 1, 1)), ("the twenty eighth of december", D(2026, 12, 28)),
    ("twenty eighth december", D(2026, 12, 28)), ("december the twenty-eighth", D(2026, 12, 28)),
    ("the third of march", D(2027, 3, 3)), ("the thirtieth", D(2026, 12, 30)), ("march the second", D(2027, 3, 2)),
    # bare day of month: the next one
    ("the 1st", D(2027, 1, 1)), ("the 28th", D(2026, 12, 28)), ("on the 30th", D(2026, 12, 30)), ("the 24th", D(2026, 12, 24)),
    ("the 5th", D(2027, 1, 5)), ("the 1st of next month", D(2027, 1, 1)), ("the 15th of next month", D(2027, 1, 15)),
    ("the 31st", D(2026, 12, 31)),
    # nth weekday of a month
    ("the last Friday of January", D(2027, 1, 29)), ("the first Monday of next month", D(2027, 1, 4)),
    ("the second Tuesday in March", D(2027, 3, 9)), ("last monday of may", D(2027, 5, 31)),
    ("the 3rd thursday of february", D(2027, 2, 18)), ("the last day of february", D(2027, 2, 28)),
    # N units from X
    ("a week from today", D(2026, 12, 31)), ("two weeks from tomorrow", D(2027, 1, 8)),
    ("a week from monday", D(2027, 1, 4)), ("3 days from friday", D(2026, 12, 28)), ("ten days from now", D(2027, 1, 3)),
    ("in twenty days", D(2027, 1, 13)), ("fifteen days from today", D(2027, 1, 8)),
    # the day before / after X
    ("the day before New Year's", D(2026, 12, 31)), ("the day after Christmas", D(2026, 12, 26)),
    ("the day before Friday", D(2026, 12, 24)), ("two days after new year's day", D(2027, 1, 3)),
    # holidays
    ("Boxing Day", D(2026, 12, 26)), ("on boxing day", D(2026, 12, 26)), ("Valentine's Day", D(2027, 2, 14)),
    ("valentines", D(2027, 2, 14)), ("Halloween", D(2027, 10, 31)), ("St Patrick's Day", D(2027, 3, 17)),
    ("Easter", D(2027, 3, 28)), ("Easter Monday", D(2027, 3, 29)), ("Good Friday", D(2027, 3, 26)),
    ("Thanksgiving", D(2027, 11, 25)), ("bonfire night", D(2027, 11, 5)), ("new year's", D(2027, 1, 1)),
    # deadline words
    ("before tomorrow", D(2026, 12, 24)), ("by Friday", D(2026, 12, 25)), ("no later than Monday", D(2026, 12, 28)),
    ("before the weekend", D(2026, 12, 25)), ("until Tuesday", D(2026, 12, 29)), ("by the 30th", D(2026, 12, 30)),
])
def test_days(p, want):
    assert day(p) == want


@pytest.mark.parametrize("p,want", [
    ("half past two this afternoon", (D(2026, 12, 24), 14, 30)),
    ("half past 7 tomorrow", (D(2026, 12, 25), 19, 30)),
    ("quarter past nine tomorrow morning", (D(2026, 12, 25), 9, 15)),
    ("quarter to six tomorrow", (D(2026, 12, 25), 17, 45)),
    ("ten past four", (D(2026, 12, 24), 16, 10)),
    ("at 9 a m", (D(2026, 12, 24), 9, 0)),
    ("9 a.m. tomorrow", (D(2026, 12, 25), 9, 0)),
    ("seven o'clock tonight", (D(2026, 12, 24), 19, 0)),
    ("tmrw 6am", (D(2026, 12, 25), 6, 0)),
    ("Mnday at 3pm", (D(2026, 12, 28), 15, 0)),
    ("the first of january at noon", (D(2027, 1, 1), 12, 0)),
])
def test_times(p, want):
    assert at(p) == want


def test_time_in_another_zone_is_converted():
    # 4pm Berlin on Monday 28 Dec, shown in the user's zone
    r = ground("4pm Berlin time on Monday", NOW)
    assert r.ok and r.value is not None
    want = dt.datetime(2026, 12, 28, 16, 0, tzinfo=ZoneInfo("Europe/Berlin"))
    assert r.value == want
    r = ground("3pm EST tomorrow", NOW)
    assert r.value == dt.datetime(2026, 12, 25, 15, 0, tzinfo=ZoneInfo("America/New_York"))
    r = ground("tomorrow at 9am Tokyo time", NOW)
    assert r.value == dt.datetime(2026, 12, 25, 9, 0, tzinfo=ZoneInfo("Asia/Tokyo"))


@pytest.mark.parametrize("p", ["when I leave the office", "after lunch", "on the way home", "the thing",
                               "24 hours before my flight", "soonish maybe"])
def test_ungroundable_stays_ungroundable(p):
    assert not ground(p, NOW).ok


@pytest.mark.parametrize("p,rule", [
    ("every evening", "FREQ=DAILY"), ("every morning at 7", "FREQ=DAILY"), ("each night", "FREQ=DAILY"),
    ("every evening at 9", "FREQ=DAILY"), ("every weekend", "FREQ=WEEKLY;BYDAY=SA,SU"),
    ("quarterly", "FREQ=MONTHLY;INTERVAL=3"), ("every quarter", "FREQ=MONTHLY;INTERVAL=3"),
    ("every three months", "FREQ=MONTHLY;INTERVAL=3"), ("twice a day", "FREQ=DAILY;BYHOUR=9,21"),
    ("three times a day", "FREQ=DAILY;BYHOUR=8,14,20"), ("every two hours", "FREQ=HOURLY;INTERVAL=2"),
    ("hourly", "FREQ=HOURLY"), ("every 30 minutes", "FREQ=MINUTELY;INTERVAL=30"),
    ("fortnightly", "FREQ=WEEKLY;INTERVAL=2"), ("biweekly", "FREQ=WEEKLY;INTERVAL=2"),
    ("every fortnight", "FREQ=WEEKLY;INTERVAL=2"), ("once a week", "FREQ=WEEKLY"), ("once a month", "FREQ=MONTHLY"),
    ("weekly on Sundays", "FREQ=WEEKLY;BYDAY=SU"), ("monthly on the 1st", "FREQ=MONTHLY;BYMONTHDAY=1"),
    ("every month on the 15th", "FREQ=MONTHLY;BYMONTHDAY=15"), ("Tuesdays, Thursdays and Saturdays",
                                                               "FREQ=WEEKLY;BYDAY=TU,TH,SA"),
    ("on Wednesdays and Sundays", "FREQ=WEEKLY;BYDAY=WE,SU"), ("every other day", "FREQ=DAILY;INTERVAL=2"),
    ("every twelve hours", "FREQ=HOURLY;INTERVAL=12"), ("annually", "FREQ=YEARLY"),
])
def test_recurrences(p, rule):
    assert to_rrule(p) == rule


@pytest.mark.parametrize("p", ["for a week", "whenever the soil looks dry", "sometimes", "every so often"])
def test_unreadable_recurrence(p):
    assert to_rrule(p) is None


@pytest.mark.parametrize("utt,want", [
    ("Remind me the day before New Year's to charge the camera", "the day before New Year's"),
    ("two days before Christmas pay the window cleaner", "two days before Christmas"),
    ("the night before Halloween buy sweets", "the night before Halloween"),
    ("remind me the day after Boxing Day to return the jumper", "the day after Boxing Day"),
    ("Remind me to cal Dna on Mnday", "Mnday"),
    ("dentist on Wendsday at 3pm", "Wendsday at 3pm"),
    ("pay rent on Fridy", "Fridy"),
])
def test_recover_offsets_and_weekday_typos(utt, want):
    from io_assistant.resolve.dates import recover_phrase
    assert (recover_phrase(utt, None) or "").lower().removeprefix("on ") == want.lower()


@pytest.mark.parametrize("utt", ["someday I'll learn Welsh", "it's my birthday soon", "a weekday class", "the holiday",
                                 "I run on Mondays", "swim on tuesdays", "Fridays are busy"])
def test_no_false_weekday_typos(utt):
    from io_assistant.resolve.dates import _clusters
    assert not _clusters(utt)


@pytest.mark.parametrize("phrase,rule", [
    ("every second Friday", "FREQ=WEEKLY;INTERVAL=2;BYDAY=FR"),
    ("every 2nd Friday", "FREQ=WEEKLY;INTERVAL=2;BYDAY=FR"),
    ("every other Friday", "FREQ=WEEKLY;INTERVAL=2;BYDAY=FR"),
    ("every second tuesday", "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU"),
    ("every third Monday", "FREQ=WEEKLY;INTERVAL=3;BYDAY=MO"),
    ("every two Fridays", "FREQ=WEEKLY;INTERVAL=2;BYDAY=FR"),
    ("every second week", "FREQ=WEEKLY;INTERVAL=2"),
    ("every 3rd day", "FREQ=DAILY;INTERVAL=3"),
    ("every Friday", "FREQ=WEEKLY;BYDAY=FR"),
    ("every 1st Monday", None),
])
def test_every_nth_weekday(phrase, rule):
    from io_assistant.resolve.dates import to_rrule
    assert to_rrule(phrase) == rule


@pytest.mark.parametrize("text,cue", [
    ("Remind me every second Friday to run payroll", "every second Friday"),
    ("water the ferns every third Sunday", "every third Sunday"),
    ("every 2nd Thursday is bin day", "every 2nd Thursday"),
])
def test_every_nth_weekday_recovered(text, cue):
    from io_assistant.resolve.dates import recover_recurrence
    assert recover_recurrence(text) == cue
