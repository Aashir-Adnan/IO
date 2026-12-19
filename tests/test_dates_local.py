"""Date grounding in the user's local zone: times, weekends, ranges, month
precision, past tense, and recovering a date/time the model dropped.

Every case runs over two fixed "now"s (morning, and late evening — when the
UTC date has already rolled over west of Greenwich) and two zones on either
side of UTC. Expectations are local wall-clock values."""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from io_assistant.resolve.dates import (
    ground,
    is_past_tense,
    local_tz,
    recover_phrase,
    to_local,
)

ZONES = ["America/New_York", "Asia/Kolkata"]
# Monday 14 Dec 2026, morning and late evening
CLOCKS = [(9, 0), (23, 30)]


@pytest.fixture(params=[(z, c) for z in ZONES for c in CLOCKS],
                ids=lambda p: f"{p[0]}@{p[1][0]:02d}")
def now(request):
    zone, (h, mi) = request.param
    return dt.datetime(2026, 12, 14, h, mi, tzinfo=ZoneInfo(zone))


def _at(now, y, mo, d, h=12, mi=0):
    return dt.datetime(y, mo, d, h, mi, tzinfo=now.tzinfo)


def _same(a, b):
    assert a is not None
    assert a == b, f"{a.isoformat()} != {b.isoformat()}"
    assert a.utcoffset() == b.utcoffset()


# --- times are kept, in the local zone -----------------------------------

@pytest.mark.parametrize("phrase,ymdhm", [
    ("Wednesday at 10am", (2026, 12, 16, 10, 0)),
    ("tomorrow at 5pm", (2026, 12, 15, 17, 0)),
    ("tomorrow 5pm", (2026, 12, 15, 17, 0)),
    ("5pm tomorrow", (2026, 12, 15, 17, 0)),
    ("noon tomorrow", (2026, 12, 15, 12, 0)),
    ("tonight at 8", (2026, 12, 14, 20, 0)),
    ("friday at 3:30pm", (2026, 12, 18, 15, 30)),
    ("next Friday at 3pm", (2026, 12, 18, 15, 0)),
    ("Dec 20 at 7:30pm", (2026, 12, 20, 19, 30)),
    ("tomorrow morning", (2026, 12, 15, 9, 0)),
    ("on Sunday at 10 a.m.", (2026, 12, 20, 10, 0)),
])
def test_time_of_day_is_kept(now, phrase, ymdhm):
    r = ground(phrase, now)
    assert r.ok
    _same(r.value, _at(now, *ymdhm))
    assert r.precision == "time"


def test_a_time_is_local_not_utc():
    ny = dt.datetime(2026, 12, 14, 9, 0, tzinfo=ZoneInfo("America/New_York"))
    r = ground("Wednesday at 10am", ny)
    assert r.value.astimezone(dt.timezone.utc).hour == 15


def test_a_date_across_dst_gets_that_days_offset():
    ny = dt.datetime(2026, 12, 14, 9, 0, tzinfo=ZoneInfo("America/New_York"))
    r = ground("June 3 at 10am", ny)
    assert r.value.utcoffset() == dt.timedelta(hours=-4)


# --- bare weekdays: future by default, most recent in past tense ------------

def test_bare_weekday_is_upcoming(now):
    _same(ground("Saturday", now).value, _at(now, 2026, 12, 19))
    _same(ground("on Sunday", now).value, _at(now, 2026, 12, 20))


def test_bare_weekday_in_past_tense_is_the_most_recent(now):
    _same(ground("Saturday", now, past=True).value, _at(now, 2026, 12, 12))
    _same(ground("on Friday", now, past=True).value, _at(now, 2026, 12, 11))
    # today's weekday, said in the past tense, is a week ago ("today" says today)
    _same(ground("Monday", now, past=True).value, _at(now, 2026, 12, 7))


def test_past_absolute_date_without_year_is_this_years():
    r = ground("March 3", dt.datetime(2026, 12, 14, 9, tzinfo=ZoneInfo("Asia/Kolkata")), past=True)
    assert r.value.date() == dt.date(2026, 3, 3)
    r = ground("December 20", dt.datetime(2026, 12, 14, 9, tzinfo=ZoneInfo("Asia/Kolkata")), past=True)
    assert r.value.date() == dt.date(2025, 12, 20)


# --- weekends, weeks, months, years ------------------------------------------

@pytest.mark.parametrize("phrase,start,end", [
    ("last weekend", (2026, 12, 12), (2026, 12, 13)),
    ("this weekend", (2026, 12, 19), (2026, 12, 20)),
    ("next weekend", (2026, 12, 26), (2026, 12, 27)),
    ("the weekend", (2026, 12, 19), (2026, 12, 20)),
    ("last week", (2026, 12, 7), (2026, 12, 13)),
    ("next week", (2026, 12, 21), (2026, 12, 27)),
    ("last month", (2026, 11, 1), (2026, 11, 30)),
    ("next month", (2027, 1, 1), (2027, 1, 31)),
    ("last year", (2025, 1, 1), (2025, 12, 31)),
])
def test_periods_ground_to_a_span(now, phrase, start, end):
    r = ground(phrase, now)
    assert r.ok
    _same(r.value, _at(now, *start))
    _same(r.end, _at(now, *end))


def test_the_weekend_in_past_tense_is_last_weekend(now):
    r = ground("over the weekend", now, past=True)
    _same(r.value, _at(now, 2026, 12, 12))
    _same(r.end, _at(now, 2026, 12, 13))


def test_last_weekend_on_a_sunday_is_the_previous_one():
    sun = dt.datetime(2026, 12, 20, 10, tzinfo=ZoneInfo("America/New_York"))
    r = ground("last weekend", sun)
    assert (r.value.date(), r.end.date()) == (dt.date(2026, 12, 12), dt.date(2026, 12, 13))
    r = ground("this weekend", sun)
    assert r.end.date() == dt.date(2026, 12, 20)


@pytest.mark.parametrize("phrase,ymd", [
    ("a couple of days ago", (2026, 12, 12)),
    ("couple days ago", (2026, 12, 12)),
    ("a few days ago", (2026, 12, 11)),
    ("two days ago", (2026, 12, 12)),
    ("a couple of weeks ago", (2026, 11, 30)),
    ("in a couple of days", (2026, 12, 16)),
    ("the day after tomorrow", (2026, 12, 16)),
    ("end of the month", (2026, 12, 31)),
])
def test_fuzzy_counts(now, phrase, ymd):
    r = ground(phrase, now)
    assert r.ok
    _same(r.value, _at(now, *ymd))


# --- month-only phrases have month precision ---------------------------------

def test_in_november_is_the_month_not_todays_day(now):
    r = ground("in November", now)
    assert r.ok and r.precision == "month"
    _same(r.value, _at(now, 2027, 11, 1))
    _same(r.end, _at(now, 2027, 11, 30))


def test_in_november_past_tense_is_this_years(now):
    r = ground("in November", now, past=True)
    _same(r.value, _at(now, 2026, 11, 1))


def test_this_month_said_as_a_plan_starts_today(now):
    r = ground("in December", now)
    assert r.precision == "month"
    _same(r.value, _at(now, 2026, 12, 14))
    _same(r.end, _at(now, 2026, 12, 31))


def test_month_with_year(now):
    r = ground("March 2027", now)
    assert r.precision == "month"
    _same(r.value, _at(now, 2027, 3, 1))


# --- ranges --------------------------------------------------------------------

@pytest.mark.parametrize("phrase,start,end", [
    ("from March 6th to March 12th 2027", (2027, 3, 6), (2027, 3, 12)),
    ("March 6th to March 12th 2027", (2027, 3, 6), (2027, 3, 12)),
    ("March 6-12", (2027, 3, 6), (2027, 3, 12)),
    ("from Dec 28 until Jan 3", (2026, 12, 28), (2027, 1, 3)),
    ("between Friday and Sunday", (2026, 12, 18), (2026, 12, 20)),
    ("Friday through Sunday", (2026, 12, 18), (2026, 12, 20)),
])
def test_ranges(now, phrase, start, end):
    r = ground(phrase, now)
    assert r.ok, phrase
    _same(r.value, _at(now, *start))
    _same(r.end, _at(now, *end))


def test_time_range_on_one_day(now):
    r = ground("Friday from 3pm to 5pm", now)
    assert r.ok
    _same(r.value, _at(now, 2026, 12, 18, 15))
    _same(r.end, _at(now, 2026, 12, 18, 17))


def test_iso_date_is_not_a_range(now):
    r = ground("2027-03-06", now)
    assert r.ok and r.end is None
    _same(r.value, _at(now, 2027, 3, 6))


# --- past tense ---------------------------------------------------------------

@pytest.mark.parametrize("text,past", [
    ("I had coffee with Maya on Saturday", True),
    ("We went hiking last weekend", True),
    ("Finished the report on Friday", True),
    ("Remind me to call Mom on Sunday", False),
    ("Book the dentist for Wednesday at 10am", False),
    ("I booked the dentist for Wednesday", False),
    ("I need to pick up dry cleaning tomorrow at 5pm", False),
    ("I'm meeting Sara on Friday", False),
    ("I will have coffee with Maya on Saturday", False),
])
def test_past_tense(text, past):
    assert is_past_tense(text) is past


# --- recovering what the model dropped -----------------------------------------

@pytest.mark.parametrize("utterance,phrase,expected", [
    ("Book the dentist for Wednesday at 10am", "Wednesday", "Wednesday at 10am"),
    ("Book the dentist for Wednesday at 10am", "Wednesday 10am", "Wednesday at 10am"),
    ("Remind me to call Mom on Sunday", None, "Sunday"),
    ("Pick up dry cleaning tomorrow at 5pm", "5pm", "tomorrow at 5pm"),
    ("Pick up dry cleaning tomorrow at 5pm", "tomorrow", "tomorrow at 5pm"),
    ("I'm off from March 6th to March 12th 2027", "March 6th", "March 6th to March 12th 2027"),
    ("Dentist at 10am on Wednesday", "Wednesday", "10am on Wednesday"),
    ("call Mom", None, None),
    ("dinner Friday and lunch Saturday", None, None),
    ("ask if Sat may come over", None, None),
    ("Remind me to call Mom on Sunday", "Sunday", "Sunday"),
    ("learn the cello someday", None, None),
])
def test_recover_phrase(utterance, phrase, expected):
    assert recover_phrase(utterance, phrase) == expected


# --- the local zone -------------------------------------------------------------

def test_local_tz_follows_tz_env(monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Kolkata")
    assert local_tz().utcoffset(dt.datetime(2026, 12, 14)) == dt.timedelta(hours=5, minutes=30)
    monkeypatch.setenv("TZ", "America/New_York")
    assert local_tz().utcoffset(dt.datetime(2026, 12, 14)) == dt.timedelta(hours=-5)


def test_to_local_converts_utc(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    u = dt.datetime(2026, 12, 16, 15, 0, tzinfo=dt.timezone.utc)
    loc = to_local(u)
    assert (loc.hour, loc.utcoffset()) == (10, dt.timedelta(hours=-5))
    assert to_local(None) is None


# --- query windows use the whole span ---------------------------------------

def test_query_window_for_a_span_covers_every_day_of_it(now):
    from io_assistant.query.plan import _ground_window
    w = _ground_window({"start": "last weekend", "end": None}, now)
    assert w.start == _at(now, 2026, 12, 12, 0, 0)
    assert w.end == _at(now, 2026, 12, 13, 23, 59).replace(second=59, microsecond=999999)


def test_query_window_day_bounds_cover_whole_days(now):
    from io_assistant.query.plan import _ground_window
    w = _ground_window({"start": "yesterday", "end": "today"}, now)
    assert w.start == _at(now, 2026, 12, 13, 0, 0)
    assert w.end.date() == dt.date(2026, 12, 14) and (w.end.hour, w.end.minute) == (23, 59)


def test_query_window_with_the_same_span_both_ends(now):
    from io_assistant.query.plan import _ground_window
    w = _ground_window({"start": "last weekend", "end": "last weekend"}, now)
    assert w.start == _at(now, 2026, 12, 12, 0, 0)
    assert w.end.date() == dt.date(2026, 12, 13) and w.end.hour == 23
