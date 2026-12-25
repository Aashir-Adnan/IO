"""Deterministic resolution of relative time phrases.

Pure module: stdlib + python-dateutil only. Must not import from
``io_assistant.backend`` or call any model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
import os
from datetime import datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil import tz as _dtz
from dateutil.relativedelta import relativedelta

__all__ = [
    "local_now",
    "local_tz",
    "local_tz_name",
    "to_local",
    "is_past_tense",
    "recover_phrase",
    "DateResult",
    "ground",
    "to_rrule",
    "recover_recurrence",
    "start_of_day",
    "is_someday_phrase",
]


@dataclass(frozen=True)
class DateResult:
    value: datetime | None
    ok: bool
    # the last day of a span ("last weekend", "March 6 to 12", "in November")
    end: datetime | None = None
    # "time" (a clock time was said), "day", "week", "month" or "year"
    precision: str | None = None


_WEEKDAYS = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}

# "no particular date" phrasing — a groundable answer of "no date", NOT an
# ungroundable failure. A bare task with one of these stays dateless instead of
# defaulting to due-today. No bare "one day" alternative — it over-matches
# idioms like "one day at a time" / "in one day" that aren't expressing "no
# particular date".
_SOMEDAY = re.compile(
    r"\b(some\s?day|eventually|some\s?point|no rush|no hurry|whenever|"
    r"at some point|down the line|in the future|"
    # event-triggered ("next time I go shopping", "when I get home"): no date
    r"next time i\b|when i (?:get|am|'m|reach|arrive)\b(?! on\b))\b",
    re.IGNORECASE,
)


def is_someday_phrase(text: str | None) -> bool:
    """True when a phrase expresses 'no particular date' ('someday',
    'eventually', 'no rush') rather than a concrete groundable time."""
    return bool(text and _SOMEDAY.search(text))


def local_tz_name() -> str | None:
    """The IANA name of the user's zone: ``$TZ``, else the zone
    ``/etc/localtime`` points at. None when neither names one (e.g. Windows)."""
    env = os.environ.get("TZ", "").lstrip(":").strip()
    if env:
        try:
            ZoneInfo(env)
            return env
        except (ZoneInfoNotFoundError, ValueError):
            pass
    try:
        target = os.path.realpath("/etc/localtime")
    except OSError:
        return None
    if "zoneinfo/" in target:
        name = target.split("zoneinfo/", 1)[1]
        try:
            ZoneInfo(name)
            return name
        except (ZoneInfoNotFoundError, ValueError):
            return None
    return None


def local_tz() -> tzinfo:
    """The user's zone — the ONE place IO learns it. The machine's zone
    (``$TZ`` / ``/etc/localtime``), DST-aware; the OS's rules when no IANA
    name is available. Postgres stores UTC; everything shown is converted
    with :func:`to_local`."""
    name = local_tz_name()
    if name:
        return ZoneInfo(name)
    return _dtz.tzlocal()


def to_local(d: datetime | None) -> datetime | None:
    """``d`` in the user's zone (a naive value is taken as already local)."""
    if d is None:
        return None
    if d.tzinfo is None:
        return d.replace(tzinfo=local_tz())
    return d.astimezone(local_tz())


def local_now() -> datetime:
    """Aware 'now' in the user's zone. Use this — not UTC — as the `now` a
    turn is grounded against, so "today" is the user's day."""
    return datetime.now(local_tz())


def start_of_day(d: datetime) -> datetime:
    """Local midnight of ``d`` — the default due moment for a bare task."""
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


# a digit, a month name, or a weekday name — enough to say a phrase carries a
# real date, so a "someday"-flavoured phrase that also names one ("by Friday,
# no rush") is not silently swallowed as dateless.
_WEEKDAY_TOKEN = r"\b(?:" + "|".join(_WEEKDAYS.keys()) + r")\b"
_DATEISH = re.compile(
    r"\d|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|" + _WEEKDAY_TOKEN,
    re.IGNORECASE,
)

_RRULE_WEEKDAY_CODE = {
    0: "MO",
    1: "TU",
    2: "WE",
    3: "TH",
    4: "FR",
    5: "SA",
    6: "SU",
}


def _normalize(phrase: str) -> str:
    from io_assistant.resolve.typos import fix_typos
    text = fix_typos(phrase).strip().lower()
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\ba\.m\.?", "am", text)
    text = re.sub(r"\bp\.m\.?", "pm", text)
    text = text.rstrip(" ,;!?.")
    if text.startswith("on "):
        text = text[3:].strip()
    if text.startswith("for "):
        text = text[4:].strip()
    return text


_UNITS = {
    "minute": "minutes",
    "minutes": "minutes",
    "min": "minutes",
    "mins": "minutes",
    "hour": "hours",
    "hours": "hours",
    "day": "days",
    "days": "days",
    "week": "weeks",
    "weeks": "weeks",
    "month": "months",
    "months": "months",
    "year": "years",
    "years": "years",
}

_NUM_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "a couple of": 2, "couple of": 2, "a couple": 2, "couple": 2,
    "a few": 3, "few": 3, "several": 3,
}
_QTY = (r"(\d+|a couple of|couple of|a couple|couple|a few|few|several|an|a|"
        r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)")


def _qty(raw: str) -> int:
    return int(raw) if raw.isdigit() else _NUM_WORDS[raw]


_MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12,
    "dec": 12,
}
_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))
_WEEKDAY_ALT = "|".join(sorted(_WEEKDAYS, key=len, reverse=True))


def _at_time(base: datetime, hour: int, minute: int = 0) -> datetime:
    return base.replace(hour=hour, minute=minute, second=0, microsecond=0)


# A bare day reference ("today", "yesterday", "last Friday", "3 days ago") has
# no time-of-day; snap it to local noon so it reads back as a day, not a
# timestamp, and never crosses a day boundary on a timezone shift.
_DAY_HOUR = 12


def _noon(d: datetime) -> datetime:
    return _at_time(d, _DAY_HOUR)


def _last_weekday(now: datetime, target: int) -> datetime:
    delta = (now.weekday() - target) % 7
    if delta == 0:
        delta = 7
    return now - timedelta(days=delta)


def _this_weekday(now: datetime, target: int) -> datetime:
    week_start = now - timedelta(days=now.weekday())
    return week_start + timedelta(days=target)


def _next_weekday(now: datetime, target: int) -> datetime:
    delta = (target - now.weekday()) % 7
    if delta == 0:
        delta = 7
    return now + timedelta(days=delta)


def _day(v: datetime, precision: str = "day") -> DateResult:
    return DateResult(_noon(v), True, None, precision)


def _span(start: datetime, end: datetime, precision: str) -> DateResult:
    return DateResult(_noon(start), True, _noon(end), precision)


_FAIL = DateResult(None, False)

# --- time of day --------------------------------------------------------------

_LEAD = r"(?:\b(?:at|@|around|about|by)\s+)?"
_TIME_RE = re.compile(
    _LEAD + r"\b(?P<h1>\d{1,2})(?::(?P<m1>\d{2}))?\s*(?P<ap>am|pm)\b"
    r"|" + _LEAD + r"\b(?P<h2>\d{1,2}):(?P<m2>\d{2})\b"
    r"|\b(?:at|@|around|about)\s+(?P<h3>\d{1,2})\b(?!\s*(?:st|nd|rd|th|of)\b)(?![:/.-]\d)"
    r"|" + _LEAD + r"\b(?P<word>noon|midday|midnight)\b"
)
_PART_RE = re.compile(
    r"(?:\b(?:in the|this)\s+)?\b(?P<part>morning|afternoon|evening|tonight|night)\b"
)
_PART_HOUR = {"morning": 9, "afternoon": 14, "evening": 20, "tonight": 20, "night": 20}
_LEAD_FILLER = re.compile(
    r"^(?:(?:on|at|by|around|about|from|over|during|the|,)\s+|,\s*)+")
_TRAIL_FILLER = re.compile(r"(?:\s+(?:on|at|by|from|around|the)|\s*,)+$")


def _strip_filler(text: str) -> str:
    text = _TRAIL_FILLER.sub("", text.strip())
    return _LEAD_FILLER.sub("", text).strip()


def _extract_time(text: str) -> tuple[str, int, int] | None:
    """Pull a clock time / part of day out of ``text``: (rest, hour, minute)."""
    hour = minute = None
    part = None
    m = _TIME_RE.search(text)
    if m:
        if m.group("h1"):
            hour, minute = int(m.group("h1")), int(m.group("m1") or 0)
            if hour > 12:
                return None
            hour = hour % 12 + (12 if m.group("ap") == "pm" else 0)
        elif m.group("h2"):
            hour, minute = int(m.group("h2")), int(m.group("m2"))
        elif m.group("h3"):
            hour, minute = int(m.group("h3")), 0
            if 1 <= hour <= 7:
                hour += 12          # "at 5" is the afternoon, not 5 in the morning
        else:
            hour, minute = {"noon": (12, 0), "midday": (12, 0),
                            "midnight": (23, 59)}[m.group("word")]
        text = (text[: m.start()] + " " + text[m.end():]).strip()
    p = _PART_RE.search(text)
    if p:
        part = p.group("part")
        text = (text[: p.start()] + " " + text[p.end():]).strip()
        if hour is None:
            hour, minute = _PART_HOUR[part], 0
        elif part != "morning" and hour < 12:
            hour += 12              # "8 tonight", "at 3 in the afternoon"
    if hour is None or hour > 23 or (minute or 0) > 59:
        return None
    rest = re.sub(r"\s+", " ", text).strip()
    if part in ("night",) and _strip_filler(rest) == "last":
        rest = "yesterday"
    return rest, hour, minute or 0


# --- days, periods, months ---------------------------------------------------

_PERIOD_RE = re.compile(r"(last|this|next|past|coming) (week|month|year)")
_WEEKEND_RE = re.compile(r"(?:(last|this|next|past|coming) )?weekend")
_END_OF_RE = re.compile(r"(?:the )?(?:end|last day) of (?:the |this )?(next )?(week|month|year)")
_WEEKDAY_RE = re.compile(r"(?:(last|this|next|coming|past) )?(" + _WEEKDAY_ALT + r")")
_MONTH_ONLY_RE = re.compile(
    r"(?:(?:in|during|since|early|mid|late|the month of)[ -])?"
    r"(?:(last|this|next|coming|past) )?(" + _MONTH_ALT + r")(?: of)?(?: (\d{4}))?")


def _month_bounds(first: datetime) -> tuple[datetime, datetime]:
    first = first.replace(day=1)
    return first, first + relativedelta(months=1) - timedelta(days=1)


def _week_bounds(d: datetime) -> tuple[datetime, datetime]:
    mon = d - timedelta(days=d.weekday())
    return mon, mon + timedelta(days=6)


def _weekend(now: datetime, which: str) -> DateResult:
    sat = now + timedelta(days=5 - now.weekday())     # Saturday of this week
    if which == "last":
        sat -= timedelta(days=7)
    elif which == "next":
        sat += timedelta(days=7)
    return _span(sat, sat + timedelta(days=1), "day")


def _period(now: datetime, which: str, unit: str, past: bool) -> DateResult:
    if which == "past":
        which = "last"
    if which == "coming":
        which = "next"
    step = {"last": -1, "this": 0, "next": 1}[which]
    if unit == "week":
        start, end = _week_bounds(now + timedelta(days=7 * step))
        prec = "week"
    elif unit == "month":
        start, end = _month_bounds(now + relativedelta(months=step))
        prec = "month"
    else:
        start = (now + relativedelta(years=step)).replace(month=1, day=1)
        end = start.replace(month=12, day=31)
        prec = "year"
    if step == 0 and not past:
        start = now                     # "this month" as a plan starts today
    return _span(start, end, prec)


def _month_only(now: datetime, qual: str | None, month: int, year: str | None,
                past: bool) -> DateResult:
    cur = now.month
    if year:
        y = int(year)
    elif qual in ("last", "past"):
        y = now.year if month < cur else now.year - 1
    elif qual in ("next", "coming"):
        y = now.year if month > cur else now.year + 1
    elif qual == "this":
        y = now.year
    elif past:
        y = now.year if month <= cur else now.year - 1
    else:
        y = now.year if month >= cur else now.year + 1
    start, end = _month_bounds(now.replace(year=y, month=month, day=1))
    if not past and (y, month) == (now.year, cur):
        start = now
    return _span(start, end, "month")


_NAMED_DAYS = {  # name: (month, day)
    "new year's eve": (12, 31), "new years eve": (12, 31),
    "new year's day": (1, 1), "new years day": (1, 1), "new year": (1, 1),
    "christmas eve": (12, 24), "christmas day": (12, 25), "christmas": (12, 25),
}
_NAMED_DAY_RE = re.compile("(" + "|".join(sorted(_NAMED_DAYS, key=len, reverse=True)) + ")")


def _named_day(now: datetime, name: str, past: bool) -> DateResult:
    month, day = _NAMED_DAYS[name]
    d = now.replace(month=month, day=day)
    if _day(d).value.date() < now.date() and not past:
        d = d.replace(year=d.year + 1)
    elif past and _day(d).value.date() > now.date():
        d = d.replace(year=d.year - 1)
    return _day(d)


def _ground_day(text: str, now: datetime, past: bool) -> DateResult | None:
    """A day/period with no clock time; None when nothing matched."""
    text = _strip_filler(text)
    if text in ("", "today", "this", "now"):
        return _day(now)
    # a few everyday words from other languages (voice/typing in Spanish, French, Hindi/Urdu)
    if text in ("yesterday", "ayer", "hier") or (text == "kal" and past):
        return _day(now - timedelta(days=1))
    if text in ("tomorrow", "mañana", "manana", "demain", "kal"):
        return _day(now + timedelta(days=1))
    if text in ("hoy", "aujourd'hui", "aaj"):
        return _day(now)
    m = _NAMED_DAY_RE.fullmatch(text)
    if m:
        return _named_day(now, m.group(1), past)
    if text in ("day after tomorrow", "the day after tomorrow"):
        return _day(now + timedelta(days=2))
    if text in ("day before yesterday", "the day before yesterday"):
        return _day(now - timedelta(days=2))

    m = _WEEKEND_RE.fullmatch(text)
    if m:
        which = m.group(1)
        if which in ("past",):
            which = "last"
        if which == "coming":
            which = "this"
        if which is None:
            which = ("this" if now.weekday() >= 5 else "last") if past else "this"
        return _weekend(now, which)

    m = _PERIOD_RE.fullmatch(text)
    if m:
        return _period(now, m.group(1), m.group(2), past)

    m = _END_OF_RE.fullmatch(text)
    if m:
        base = now + (relativedelta(**{m.group(2) + "s": 1}) if m.group(1) else timedelta())
        if m.group(2) == "week":
            return _day(_week_bounds(base)[1])
        if m.group(2) == "month":
            return _day(_month_bounds(base)[1])
        return _day(base.replace(month=12, day=31))

    # "2 years now" / "for 2 years now" — an ongoing state that began N units ago
    m = re.fullmatch(_QTY + r" ([a-z]+?)s? now", text)
    if m and m.group(2) in _UNITS:
        return _day(now - relativedelta(**{_UNITS[m.group(2)]: _qty(m.group(1))}))

    m = re.fullmatch(r"(?:in )?" + _QTY + r" ([a-z]+?)s? ago", text)
    sign = -1
    if not m:
        m = re.fullmatch(r"(?:in )?" + _QTY + r" ([a-z]+?)s?(?: from now)?", text)
        sign = 1
    if m and m.group(2) in _UNITS:
        unit = _UNITS[m.group(2)]
        v = now + relativedelta(**{unit: sign * _qty(m.group(1))})
        if unit in ("minutes", "hours"):
            return DateResult(v.replace(second=0, microsecond=0), True, None, "time")
        return _day(v)

    m = _WEEKDAY_RE.fullmatch(text)
    if m:
        qualifier, target = m.group(1), _WEEKDAYS[m.group(2)]
        if qualifier in ("last", "past"):
            return _day(_last_weekday(now, target))
        if qualifier == "this":
            return _day(_this_weekday(now, target))
        if qualifier in ("next", "coming"):
            return _day(_next_weekday(now, target))
        if past:
            # "I had coffee on Saturday", said on a Saturday, is last week's:
            # someone meaning today says "today".
            return _day(_last_weekday(now, target))
        return _day(_next_weekday(now, target))

    m = _MONTH_ONLY_RE.fullmatch(text)
    if m:
        return _month_only(now, m.group(1), _MONTHS[m.group(2)], m.group(3), past)

    # Last resort — an absolute or ISO date ("the 10th of september",
    # "sept 10", "2026-09-10"). dateutil is fuzzy so it skips filler words;
    # the year defaults to now's.
    grounded = _parse_absolute(text, now, past)
    if grounded is not None:
        return _day(grounded)
    return None


def _ground_one(text: str, now: datetime, past: bool) -> DateResult:
    t = _extract_time(text)
    if t is not None:
        rest, hour, minute = t
        base = _ground_day(rest, now, past)
        if base is None or base.value is None:
            return _FAIL
        return DateResult(_at_time(base.value, hour, minute), True, None, "time")
    return _ground_day(text, now, past) or _FAIL


# --- ranges -------------------------------------------------------------------

_RANGE_RE = re.compile(
    r"^(?:from |between )?(.+?)\s+(?:to|until|till|til|through|thru|and|-|–|—)\s+(.+)$")
_DASH_DAYS_RE = re.compile(
    r"^(?:from )?(?:(?P<m1>" + _MONTH_ALT + r")\.? )?(?P<d1>\d{1,2})(?:st|nd|rd|th)?"
    r"\s*[-–]\s*(?P<d2>\d{1,2})(?:st|nd|rd|th)?(?: (?:of )?(?P<m2>" + _MONTH_ALT + r"))?"
    r"(?P<y>,? \d{4})?$")
_YEAR_RE = re.compile(r"\b(\d{4})\b")


def _ground_range(text: str, now: datetime, past: bool) -> DateResult | None:
    m = _DASH_DAYS_RE.fullmatch(text)
    if m and (m.group("m1") or m.group("m2")):
        mon = m.group("m1") or m.group("m2")
        yr = m.group("y") or ""
        a, b = f"{mon} {m.group('d1')}{yr}", f"{mon} {m.group('d2')}{yr}"
    else:
        m = _RANGE_RE.fullmatch(text)
        if not m:
            return None
        a, b = m.group(1), m.group(2)
        if " and " in text and not text.startswith("between "):
            return None
    ya, yb = _YEAR_RE.search(a), _YEAR_RE.search(b)
    if yb and not ya:
        with_year = _ground_one(f"{a} {yb.group(1)}", now, past)
        ra = with_year if with_year.ok else _ground_one(a, now, past)
    else:
        ra = _ground_one(a, now, past)
    if not ra.ok or ra.value is None:
        return None
    start = ra.value
    bb = _strip_filler(b)
    day_only = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?", bb)
    if day_only:
        end = start.replace(day=1) + relativedelta(day=int(day_only.group(1)))
        if end < start:
            end = end + relativedelta(months=1)
        return DateResult(start, True, _noon(end), ra.precision)
    t = _extract_time(bb)
    if t is not None and _strip_filler(t[0]) == "":
        return DateResult(start, True, _at_time(start, t[1], t[2]), ra.precision)
    rb = _ground_one(bb, now, past)
    if not rb.ok or rb.value is None:
        return None
    end = rb.end or rb.value
    if end < start and not yb:
        end = end + relativedelta(years=1)
    if end < start:
        return None
    return DateResult(start, True, end, ra.precision)


def ground(phrase: str | None, now: datetime, *, past: bool = False) -> DateResult:
    """Ground a date phrase against ``now`` (aware, in the user's zone).

    ``past`` = the sentence is in the past tense, so a bare weekday / month is
    the most recent one ("I had coffee on Saturday"), not the next one.
    Spans ("last weekend", "March 6 to 12", "in November") set ``end``."""
    if phrase is None or not phrase.strip():
        return DateResult(None, True)

    # A mixed phrase ("by Friday, no rush", "Tuesday whenever") carries a real
    # date token alongside the someday marker — ground the date, don't let the
    # someday wording swallow it.
    if is_someday_phrase(phrase) and not _DATEISH.search(phrase):
        return DateResult(None, True)

    text = _normalize(phrase)
    if text == "now":
        return DateResult(now, True, None, "time")

    # an ISO date has dashes but is never a range
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        rng = _ground_range(text, now, past)
        if rng is not None:
            return rng
    return _ground_one(text, now, past)


def _parse_absolute(phrase: str, now: datetime, past: bool = False) -> datetime | None:
    from dateutil import parser as _dateparser

    base = _noon(now).replace(tzinfo=None)
    try:
        dt = _dateparser.parse(phrase, default=base, fuzzy=True)
    except (ValueError, OverflowError):
        return None
    # dateutil hands back a naive wall time (or the fixed offset it read);
    # attach the user's zone so the offset is the one in force on THAT day.
    dt = dt.replace(tzinfo=now.tzinfo)
    # a fuzzy parse that landed exactly on the default AND had no date-like
    # token to work from learned nothing ("some time soon-ish maybe"). A month
    # name or digit means the phrase really is a date that just happens to fall
    # on today's noon.
    if dt.replace(tzinfo=None) == base and not _DATEISH.search(phrase):
        return None
    if not re.search(r"\d{4}", phrase):
        if past and dt.date() > now.date():
            dt = dt.replace(year=dt.year - 1)    # "on March 3" said looking back
        elif not past and dt.date() < now.date() - timedelta(days=1):
            dt = dt.replace(year=dt.year + 1)    # a passed month/day → next year
    if abs((dt - now).days) > 366 * 5:
        return None
    return dt


# --- past tense ----------------------------------------------------------------

_FUTURE_RE = re.compile(
    r"\b(?:will|won't|wont|shall|going to|gonna|need to|needs to|have to|has to|"
    r"got to|gotta|must|should|remind|plan to|planning|want to|wanna|upcoming|"
    r"tomorrow|next|later|tonight|soon|book|schedule|due|appointment|don't forget|"
    r"make sure)\b|'ll\b"
    r"|\bfor (?:this |next |the )?(?:" + _WEEKDAY_ALT + r"|tomorrow|tonight)\b"
    r"|\b(?:i'm|i am|we're|we are|he's|she's|they're|it's) \w+ing\b",
    re.IGNORECASE,
)
_PAST_RE = re.compile(
    r"\b(?:had|was|were|did|went|met|saw|ate|got|made|took|came|gave|told|said|"
    r"found|lost|won|caught|bought|spent|paid|left|ran|drank|wrote|sent|brought|"
    r"thought|felt|kept|slept|sat|stood|heard|flew|drove|rode|swam|began|forgot|"
    r"chose|broke|spoke|wore|sold|taught|fought|built|held|became|threw|grew)\b"
    r"|\b[a-z]{3,}ed\b",
    re.IGNORECASE,
)
_NOT_PAST = {"speed", "embed", "bleed", "breed", "proceed", "succeed", "exceed",
             "indeed", "hundred", "sacred", "naked", "wicked", "kindred", "tweed",
             "greed", "need", "seed", "feed", "weed", "deed", "shed", "bed", "red"}


def is_past_tense(text: str | None) -> bool:
    """True when the sentence talks about something that already happened.
    A cheap verb-form check: a past verb and no future/plan marker."""
    if not text:
        return False
    if _FUTURE_RE.search(text):
        return False
    return any(m.group(0).lower() not in _NOT_PAST for m in _PAST_RE.finditer(text))


# --- recovering a date/time the model dropped ----------------------------------

_MON_FULL = "january|february|march|april|june|july|august|september|october|november|december"
_MON_ABBR = "jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec"
_WD_FULL = "monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_UNIT_ALT = r"(?:minutes?|mins?|hours?|days?|weeks?|months?|years?)"
_TOKEN_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}\b"
    r"|\b(?:(?:last|this|next|coming|past)\s+)?(?:" + _WD_FULL + r")\b(?!s)"
    r"|\b(?:the\s+)?day\s+(?:after\s+tomorrow|before\s+yesterday)\b"
    r"|\b(?:today|tonight|tomorrow|yesterday)\b"
    r"|\b(?:last|this|next|past|coming)\s+(?:week|weekend|month|year|morning|afternoon|evening|night)\b"
    r"|\b(?:over\s+)?the\s+weekend\b"
    r"|\b(?:end|last\s+day)\s+of\s+(?:the\s+|this\s+|next\s+)?(?:week|month|year)\b"
    r"|\b(?:mañana|manana|demain|kal|hoy|ayer|hier|aaj)\b"
    r"|\bnew\s+year(?:'?s)?(?:\s+(?:eve|day))?\b|\bchristmas(?:\s+(?:eve|day))?\b"
    r"|\b(?:in\s+)?" + _QTY + r"\s+" + _UNIT_ALT + r"\s+(?:ago|from\s+now)\b"
    r"|\bin\s+" + _QTY + r"\s+" + _UNIT_ALT + r"\b"
    r"|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:" + _MON_FULL + r"|may|" + _MON_ABBR + r")\b(?:,?\s+\d{4})?"
    r"|\b(?:(?:" + _MON_FULL + r")|may(?=\s*\d)|(?:" + _MON_ABBR + r")\.?(?=\s*\d))"
    r"(?:\s+\d{1,2}(?:st|nd|rd|th)?\b)?(?:\s*[-–]\s*\d{1,2}(?:st|nd|rd|th)?\b)?(?:,?\s+\d{4})?\b"
    r"|\bin\s+may\b"
    r"|\bthe\s+\d{1,2}(?:st|nd|rd|th)\b"
    r"|\b\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)(?!\w)"
    r"|\b\d{1,2}:\d{2}\b"
    r"|\b(?:noon|midnight|midday)\b"
    r"|\bat\s+\d{1,2}\b(?![:.]?\d|\s*(?:st|nd|rd|th|%)\b)"
    r"|(?P<mod>\b(?:in\s+the\s+)?(?:morning|afternoon|evening|night)\b)",
    re.IGNORECASE,
)
_GAP_RE = re.compile(
    r"(?:\s*(?:,|-|–|\b(?:at|on|around|about|by|from|to|until|till|through|thru|and|of|the)\b)\s*)*",
    re.IGNORECASE,
)


def _clusters(utterance: str) -> list[tuple[int, int]]:
    """Spans of the utterance that read as one date expression: date/time
    tokens joined only by connector words ("Wednesday at 10am",
    "March 6th to March 12th 2027")."""
    out: list[list[int]] = []
    for m in _TOKEN_RE.finditer(utterance):
        is_mod = bool(m.group("mod"))
        if out:
            gap = utterance[out[-1][1]: m.start()]
            joined = (gap.strip() == "" or "in the" in m.group(0).lower()) if is_mod \
                else bool(_GAP_RE.fullmatch(gap))
            if joined:
                out[-1][1] = m.end()
                continue
        if not is_mod:
            out.append([m.start(), m.end()])
    return [(a, b) for a, b in out]


def recover_phrase(utterance: str | None, phrase: str | None) -> str | None:
    """The date phrase to ground for a record, recovered from the utterance
    when the model dropped it or part of it (the day, the time, a range end).

    - no phrase: the utterance's one date expression, if it has exactly one;
    - a phrase found in the utterance: widened to the whole expression around
      it ("Wednesday" → "Wednesday at 10am");
    - a paraphrase not found verbatim: the utterance's one expression, when it
      grounds to the same day (or the phrase doesn't ground at all).
    Deterministic; never invents a date the user didn't say."""
    if not utterance:
        return phrase
    if phrase is None and is_someday_phrase(utterance):
        return None
    spans = _clusters(utterance)
    probe = datetime(2026, 1, 5, 9, 0)  # any fixed Monday: groundability only

    def _ok(s: str) -> bool:
        r = ground(s, probe)
        return r.ok and r.value is not None

    if not phrase:
        if len(spans) == 1:
            text = utterance[spans[0][0]: spans[0][1]]
            return text if _ok(text) else None
        return None

    needle = re.sub(r"\s+", " ", phrase.strip())
    hay = utterance.lower()
    i = hay.find(needle.lower())
    if i >= 0:
        j = i + len(needle)
        for a, b in spans:
            if a <= i < b or a < j <= b or (i <= a and b <= j):
                lo, hi = min(a, i), max(b, j)
                text = utterance[lo:hi]
                if (lo, hi) != (i, j) and _ok(text):
                    return text
                return phrase
        return phrase
    if len(spans) == 1:
        text = utterance[spans[0][0]: spans[0][1]]
        if not _ok(text):
            return phrase
        pr, cr = ground(phrase, probe), ground(text, probe)
        if not pr.ok or pr.value is None or pr.value.date() == cr.value.date():
            return text
    return phrase


def to_rrule(phrase: str | None) -> str | None:
    """RFC-5545 rule for a repeat phrase, or None when it can't be read (the
    gate then asks). A time of day in the phrase ("every weekday at 9", "every
    Sunday evening") is dropped: the rule is the days only."""
    if phrase is None or not phrase.strip():
        return None
    text = _normalize(phrase)
    had_time = False
    for rx in (_TIME_RE, _PART_RE):
        text, n = rx.subn(" ", text)
        had_time = had_time or bool(n)
    text = re.sub(r"\b(?:on|at|in the|of|the)\b", " ", text)
    text = re.sub(r"\s+", " ", text).strip()

    if text in ("every day", "daily", "each day", "everyday") or (had_time and text in ("every", "each", "daily")):
        return "FREQ=DAILY"
    if text in ("every weekday", "weekdays", "every week day", "each weekday"):
        return "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
    if text in ("every weekend", "weekends", "each weekend"):
        return "FREQ=WEEKLY;BYDAY=SA,SU"
    if text in ("every week", "weekly"):
        return "FREQ=WEEKLY"
    if text in ("every month", "monthly"):
        return "FREQ=MONTHLY"
    if text in ("every year", "yearly", "annually"):
        return "FREQ=YEARLY"

    # "every other Tuesday" / "every second week" / "every 3 days" / "every two weeks"
    m = re.fullmatch(r"every (?:(other|second)|" + _QTY + r") ?([a-z]+?)s?", text)
    if m:
        n = 2 if m.group(1) else _qty(m.group(2))
        unit = m.group(3)
        if unit in _WEEKDAYS and m.group(1):
            return f"FREQ=WEEKLY;INTERVAL=2;BYDAY={_RRULE_WEEKDAY_CODE[_WEEKDAYS[unit]]}"
        elif unit in ("day", "week", "month", "year"):
            freq = unit.upper().replace("DAY", "DAILY").replace("WEEK", "WEEKLY") \
                .replace("MONTH", "MONTHLY").replace("YEAR", "YEARLY")
            return f"FREQ={freq}" + (f";INTERVAL={n}" if n > 1 else "")

    # "every Monday and Thursday", "every Friday", "fridays"
    m = re.fullmatch(r"(?:every |each )?((?:[a-z]+?s?)(?: and [a-z]+?s?)*)", text)
    if m:
        days = [d if d in _WEEKDAYS else d[:-1] for d in m.group(1).split(" and ")]
        if all(d in _WEEKDAYS for d in days) and (text.startswith(("every ", "each ")) or text.endswith("s")):
            return "FREQ=WEEKLY;BYDAY=" + ",".join(
                _RRULE_WEEKDAY_CODE[_WEEKDAYS[d]] for d in days)

    # day of the month: "first of the month", "1st of every month", "last day of every month"
    m = re.fullmatch(r"(?:(\d{1,2})(?:st|nd|rd|th)?|(first)|(last day)) (?:every|each) month", text)
    if m:
        day = -1 if m.group(3) else (1 if m.group(2) else int(m.group(1)))
        if day == -1 or 1 <= day <= 31:
            return f"FREQ=MONTHLY;BYMONTHDAY={day}"

    # yearly on a date: "yearly March 3rd", "every March 3rd"
    m = re.fullmatch(r"(?:yearly|annually|every year|every) (" + _MONTH_ALT + r") (\d{1,2})(?:st|nd|rd|th)?", text)
    if m and 1 <= int(m.group(2)) <= 31:
        return f"FREQ=YEARLY;BYMONTH={_MONTHS[m.group(1)]};BYMONTHDAY={int(m.group(2))}"
    return None


_CUE_RE = re.compile(r"\b(?:yearly|annually|daily|weekly|monthly|every|each)\b[^,.;!?]*", re.IGNORECASE)


def recover_recurrence(utterance: str | None) -> str | None:
    """The repeat phrase the utterance states ("yearly on March 3rd", "every
    other Tuesday"), for when the model put it in a date slot or dropped it.
    Starts at a cue word and shortens until it parses; None if nothing does."""
    for m in _CUE_RE.finditer(utterance or ""):
        words = m.group(0).split()
        for n in range(len(words), 0, -1):
            cand = " ".join(words[:n])
            if to_rrule(cand):
                return cand
    return None
