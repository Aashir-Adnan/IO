"""Common questions answered without the model: keyword match → SQL → template.

Deterministic first (rules/llm-boundaries.md). A query turn costs route +
plan + phrase on the model (~2–3 s on the local 4B) and the small model got
the common ones wrong (a count of 0 with two open tasks, "no birthdays" with
one stored). These intents are recognised by anchored regex over the WHOLE
message; anything with more in it ("what work do I have today", "…and add
milk") doesn't match and goes through the normal plan pipeline.

| intent       | example                        | answer                          |
|--------------|--------------------------------|---------------------------------|
| tasks        | what do I need to do today?    | open records due in the window (incl. overdue); no window = all open |
| count_tasks  | how many tasks do I have?      | count of open records           |
| agenda       | what's on this week?           | dated records + occasions in the window, plus overdue open tasks |
| birthdays    | any birthdays coming up?       | next anniversary within 30 days |
| last_seen    | when did I last see Ali?       | latest past record linked to the person |

Windows: today / tomorrow / this week (= the next 7 days, so it works on a
Sunday) / this weekend / this month — computed here, never by the model.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import func, or_, select

from io_assistant.db import models as m
from io_assistant.extract.ack_template import day_label
from io_assistant.resolve.dates import start_of_day

__all__ = ["QueryIntent", "match_query_intent", "answer_intent", "IntentAnswer"]

_W = r"(?P<win>today|tonight|tomorrow|this\s+week|this\s+weekend|this\s+month)"
_FOR_W = rf"(?:\s+(?:for\s+)?{_W})?"


def _full(p: str) -> re.Pattern:
    return re.compile(rf"^\s*(?:io[,\s]+)?{p}\s*[?.!]*\s*$", re.I)


_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("count_tasks", _full(r"how\s+many\s+(?:open\s+)?(?:tasks|to-?dos)"
                          r"(?:\s+(?:do\s+i\s+have|are\s+(?:there|left|open)|have\s+i\s+got))?"
                          + _FOR_W)),
    ("count_tasks", _full(r"how\s+many\s+things\s+(?:do\s+i\s+have\s+)?to\s+do" + _FOR_W)),
    ("tasks", _full(r"what\s+(?:do|else\s+do)\s+i\s+(?:need|have|got)\s+to\s+do" + _FOR_W)),
    ("tasks", _full(r"what'?s\s+on\s+my\s+(?:plate|to-?do(?:\s+list)?|list)" + _FOR_W)),
    ("tasks", _full(r"(?:(?:and\s+)?now\s+)?what'?s\s+on\s+my\s+list" + _FOR_W)),
    # "did I pay the council tax?": the status of a task, from its row
    ("did_i", _full(r"(?:have|did)\s+i\s+(?:already\s+|ever\s+)?(?!(?:say|tell|mention|note|write|add|save|see|meet|"
                    r"saw|met|hang|catch|ask|talk|speak|book\s+a|get\s+any)\b)(?P<what>[\w' -]{3,60}?)(?:\s+yet|\s+already)?")),
    # "what did I spend on December 22nd?"
    ("spent", _full(r"(?:what|how\s+much)\s+did\s+i\s+spend\s+(?P<when>(?:on|in|over|last|this|yesterday|today)\b[\w' -]*?)")),
    # a named list: "read me my movie list", "how many things are on my grocery list?"
    ("count_list", _full(r"how\s+many\s+(?:things|items|entries|\w+s)\s+(?:are\s+|do\s+i\s+have\s+)?(?:there\s+)?(?:on|in)\s+"
                         r"(?:my|the|our)\s+(?P<coll>[\w' -]+?)\s+list")),
    ("list", _full(r"(?:(?:can\s+you\s+)?(?:read|show|give|tell)\s+(?:me\s+)?|list\s+|what'?s\s+|what\s+is\s+|what\s+are\s+)?"
                   r"(?:(?:on|in)\s+|the\s+(?:things|items)\s+on\s+)?(?:my|the|our)\s+(?P<coll>(?!to-?do\b)[\w' -]+?)\s+list")),
    ("tasks", _full(r"(?:show\s+me\s+|list\s+)?my\s+(?:open\s+)?(?:tasks|to-?dos)" + _FOR_W)),
    ("tasks", _full(r"what\s+tasks\s+do\s+i\s+have" + _FOR_W)),
    ("tasks", _full(r"(?:is\s+there\s+)?anything\s+due" + _FOR_W)),
    ("tasks", _full(r"what'?s\s+(?:due|outstanding)" + _FOR_W)),
    ("agenda", _full(rf"what'?s\s+(?:on|happening|planned|scheduled)\s+(?:for\s+)?{_W}")),
    ("agenda", _full(r"what\s+(?:do\s+i\s+have|have\s+i\s+got)\s+"
                     rf"(?:on\s+|planned\s+|scheduled\s+)?(?:for\s+)?{_W}")),
    ("agenda", _full(rf"(?:what'?s\s+)?my\s+(?:schedule|agenda)\s+(?:for\s+)?{_W}")),
    ("birthdays", _full(r"(?:are\s+there\s+)?any\s+(?:upcoming\s+)?birthdays"
                        r"(?:\s+(?:coming\s+up|soon|upcoming))?")),
    ("birthdays", _full(r"(?:upcoming|next)\s+birthdays?|birthdays\s+coming\s+up")),
    ("birthdays", _full(r"whose\s+birthday\s+is\s+(?:next|coming\s+up|soon)"
                        r"|when'?s\s+the\s+next\s+birthday")),
    ("last_seen", _full(r"when\s+(?:did\s+i\s+last\s+(?:see|meet|hang\s+out\s+with|catch\s+up\s+with)"
                        r"|was\s+the\s+last\s+time\s+i\s+(?:saw|met))\s+"
                        r"(?P<who>[\w'\-]+(?:\s+[\w'\-]+){0,2}?)")),
]


@dataclass
class QueryIntent:
    name: str                  # tasks | count_tasks | agenda | birthdays | last_seen | list | count_list
    window: str | None = None  # today | tomorrow | this week | this weekend | this month
    entity: str | None = None
    collection: str | None = None


@dataclass
class IntentAnswer:
    text: str
    record_ids: list[int]


def match_query_intent(text: str) -> QueryIntent | None:
    t = (text or "").strip()
    if not t or len(t.split()) > 12:
        return None
    for name, pat in _PATTERNS:
        mt = pat.match(t)
        if not mt:
            continue
        g = mt.groupdict()
        win = re.sub(r"\s+", " ", (g.get("win") or "").lower()) or None
        if win == "tonight":
            win = "today"
        return QueryIntent(name=name, window=win, entity=(g.get("who") or g.get("what") or g.get("when") or None),
                           collection=(g.get("coll") or None))
    return None


# ── windows and labels (Python date math, never the model's) ─────────────
def _window(win: str | None, now: datetime) -> tuple[datetime, datetime] | None:
    sod = start_of_day(now)
    if win is None:
        return None
    if win == "today":
        return sod, sod + timedelta(days=1)
    if win == "tomorrow":
        return sod + timedelta(days=1), sod + timedelta(days=2)
    if win == "this week":
        return sod, sod + timedelta(days=7)
    if win == "this weekend":
        wd = now.weekday()
        sat = sod + timedelta(days=(5 - wd) if wd <= 5 else -1)
        return sat, sat + timedelta(days=2)
    if win == "this month":
        first_next = (sod.replace(day=1) + timedelta(days=32)).replace(day=1)
        return sod, first_next
    return None


def _local(ts: datetime, now: datetime) -> datetime:
    return ts.astimezone(now.tzinfo) if now.tzinfo else ts


def _label(ts: datetime, now: datetime) -> str:
    d = _local(ts, now).date()
    lab = day_label(d, now.date())
    return lab + (f" {d.year}" if d.year != now.year and lab[0].isupper() else "")


def _on(ts: datetime, now: datetime) -> str:
    lab = _label(ts, now)
    return lab if lab in ("today", "yesterday", "tomorrow") else f"on {lab}"


def _next_anniversary(d: date, today: date) -> date:
    for year in (today.year, today.year + 1):
        try:
            cand = d.replace(year=year)
        except ValueError:          # 29 Feb in a non-leap year
            cand = date(year, 3, 1)
        if cand >= today:
            return cand
    return d


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


# ── answers ───────────────────────────────────────────────────────────────
def _open_tasks(session, now, win):
    stmt = select(m.Record).where(m.Record.status == "open")
    w = _window(win, now)
    if w is not None:
        stmt = stmt.where(m.Record.due_at.isnot(None), m.Record.due_at < w[1])
    stmt = stmt.order_by(m.Record.due_at.asc().nulls_last(), m.Record.created_at.asc())
    return session.execute(stmt).scalars().all()


def _task_line(r, now) -> str:
    if r.due_at is None:
        return f"- {r.title}"
    if r.due_at < now:
        return f"- {r.title} (overdue, was due {_label(r.due_at, now)})"
    return f"- {r.title} (due {_label(r.due_at, now)})"


def _tasks(session, qi, now) -> IntentAnswer:
    rows = _open_tasks(session, now, qi.window)
    if not rows:
        return IntentAnswer(f"Nothing for {qi.window}." if qi.window else "Nothing open.", [])
    head = (f"{_plural(len(rows), 'thing')} for {qi.window}:" if qi.window
            else f"{len(rows)} open:")
    return IntentAnswer("\n".join([head] + [_task_line(r, now) for r in rows[:40]]),
                        [r.id for r in rows[:40]])


def _count(session, qi, now) -> IntentAnswer:
    n = len(_open_tasks(session, now, qi.window))
    tail = f" for {qi.window}" if qi.window else ""
    if n == 0:
        return IntentAnswer(f"You have no open tasks{tail}.", [])
    return IntentAnswer(f"You have {_plural(n, 'open task')}{tail}.", [])


def _birthday_dates(session, today: date) -> list[tuple[date, str]]:
    out: list[tuple[date, str]] = []
    for o in session.execute(
        select(m.Occasion).where(m.Occasion.name.ilike("%birthday%"),
                                 m.Occasion.date.isnot(None))
    ).scalars():
        out.append((_next_anniversary(o.date, today), o.name))
    names = {n.lower() for _, n in out}
    for r in session.execute(
        select(m.Record).where(
            (m.Record.kind.ilike("%birthday%")) | (m.Record.title.ilike("%birthday%")))
    ).scalars():
        when = r.occurred_at or r.due_at
        if when is not None and r.title.lower() not in names:
            out.append((_next_anniversary(when.date(), today), r.title))
    return out


def _birthdays(session, qi, now) -> IntentAnswer:
    today = now.date()
    soon = sorted((d, n) for d, n in _birthday_dates(session, today)
                  if (d - today).days <= 30)
    if not soon:
        return IntentAnswer("No birthdays in the next 30 days.", [])
    return IntentAnswer("Coming up:\n" + "\n".join(
        f"- {n}, {day_label(d, today)}" for d, n in soon), [])


def _agenda(session, qi, now) -> IntentAnswer:
    ws, we = _window(qi.window, now)
    when = func.coalesce(m.Record.occurred_at, m.Record.due_at)
    rows = session.execute(
        select(m.Record).where(when >= ws, when < we,
                               m.Record.status.is_distinct_from("dropped"))
        .order_by(when.asc())
    ).scalars().all()
    items: list[tuple[datetime, str]] = []
    ids: list[int] = []
    for r in rows:
        ts = r.occurred_at or r.due_at
        lab = _label(ts, now)
        line = f"- {r.title}, due {lab}" if r.occurred_at is None else f"- {r.title}, {lab}"
        if r.status == "done":
            line += " (done)"
        items.append((ts, line))
        ids.append(r.id)
    for d, n in _birthday_dates(session, now.date()):
        ts = datetime(d.year, d.month, d.day, tzinfo=now.tzinfo)
        if ws <= ts < we:
            items.append((ts, f"- {n}, {day_label(d, now.date())}"))
    for o in session.execute(
        select(m.Occasion).where(~m.Occasion.name.ilike("%birthday%"),
                                 m.Occasion.date.isnot(None))
    ).scalars():
        ts = datetime(o.date.year, o.date.month, o.date.day, tzinfo=now.tzinfo)
        if ws <= ts < we:
            items.append((ts, f"- {o.name}, {day_label(o.date, now.date())}"))
    overdue = []
    if ws <= now:
        overdue = session.execute(
            select(m.Record).where(m.Record.status == "open", m.Record.due_at < ws)
            .order_by(m.Record.due_at.asc())
        ).scalars().all()
    items.sort(key=lambda x: x[0])
    lines = [line for _, line in items]
    lines += [f"- {r.title}, overdue since {_label(r.due_at, now)}" for r in overdue]
    ids += [r.id for r in overdue]
    label = qi.window
    if not lines:
        return IntentAnswer(f"Nothing on {label}.", [])
    return IntentAnswer(f"{label[0].upper()}{label[1:]}:\n" + "\n".join(lines[:40]), ids[:40])


def _last_seen(session, qi, now, resolver) -> IntentAnswer:
    name = (qi.entity or "").strip()
    pid = resolver.lookup("person", name) if resolver is not None else None
    if pid is None:
        return IntentAnswer(f"I don't know anyone called {name} yet.", [])
    person = session.get(m.Person, pid)
    shown = person.canonical_name if person is not None else name
    rec = session.execute(
        select(m.Record)
        .join(m.RecordPerson, m.RecordPerson.record_id == m.Record.id)
        .where(m.RecordPerson.person_id == pid, m.Record.occurred_at.isnot(None),
               m.Record.occurred_at <= now)
        .order_by(m.Record.occurred_at.desc()).limit(1)
    ).scalars().first()
    if rec is None:
        return IntentAnswer(f"I don't have a record of you seeing {shown}.", [])
    return IntentAnswer(f"You last saw {shown} {_on(rec.occurred_at, now)}: {rec.title}.",
                        [rec.id])


_LIST_SYN = [{"movie", "movies", "film", "films", "watch", "watchlist", "cinema"},
             {"book", "books", "read", "reading", "novel", "novels"},
             {"grocery", "groceries", "shopping", "food", "supermarket"},
             {"gift", "gifts", "present", "presents", "idea", "ideas"},
             {"packing", "pack", "luggage", "trip"}, {"restaurant", "restaurants", "eat", "dining"},
             {"hardware", "diy", "tools"}, {"show", "shows", "tv", "series"}]


def _list_words(s: str) -> set[str]:
    words = {w for w in re.findall(r"[a-z]+", (s or "").lower().replace("_", " "))
             if w not in {"to", "the", "my", "list", "a", "of", "for", "and"}}
    out = set(words)
    for w in words:
        for g in _LIST_SYN:
            if w in g or w.rstrip("s") in g:
                out |= g
    return out


def _resolve_list(session, phrase: str):
    """(name, kind) for "movie", "grocery", "to-read"...: a learned collection by its
    name/noun/synonyms, else a record kind that open records use. None if unclear."""
    want = _list_words(phrase)
    if not want:
        return None
    best, pick = 0, None
    for c in session.execute(select(m.Collection)).scalars():
        have = _list_words(" ".join([c.name, c.kind_slug, c.item_noun or "", *(c.synonyms or [])]))
        sc = len(want & have)
        if sc > best:
            best, pick = sc, (c.name, c.kind_slug)
    kinds = [k for (k,) in session.execute(
        select(m.Record.kind).where(or_(m.Record.status == "open", m.Record.status.is_(None))).distinct())]
    for k in kinds:
        sc = len(want & _list_words(k))
        if sc > best:
            best, pick = sc, (k.replace("_", " ") + " list", k)
    return pick if best else None


def _list_items(session, qi, now, count: bool):
    got = _resolve_list(session, qi.collection or "")
    if got is None:
        return None
    name, kind = got
    rows = session.execute(
        select(m.Record).where(m.Record.kind == kind, or_(m.Record.status == "open", m.Record.status.is_(None)))
        .order_by(m.Record.created_at, m.Record.id)).scalars().all()
    label = name if name.lower().endswith("list") or " " in name else f"{name} list"
    if not rows:
        return IntentAnswer(f"Your {label} is empty.", [])
    titles = [r.title for r in rows]
    if count:
        return IntentAnswer(f"{_plural(len(rows), 'item')} on your {label}: " + ", ".join(titles[:12])
                            + ("…" if len(titles) > 12 else "") + ".", [r.id for r in rows][:12])
    return IntentAnswer(f"On your {label}:\n" + "\n".join(f"- {t}" for t in titles[:30]), [r.id for r in rows][:30])


_PAST = {"paid": "pay", "rang": "ring", "sent": "send", "bought": "buy", "took": "take", "made": "make",
         "wrote": "write", "did": "do", "went": "go", "got": "get", "gave": "give", "told": "tell"}


def _status_of(session, qi, now):
    """The task the question names (fuzzy, every content word), and what its row says."""
    from rapidfuzz import fuzz
    what = (qi.entity or "").strip()
    words = [_PAST.get(w, w) for w in re.findall(r"[a-z']+", what.lower())]
    if len(words) < 2:
        return None
    q = " ".join(words)
    best, pick = 0.0, None
    for r in session.execute(select(m.Record).where(m.Record.status.is_not(None))).scalars():
        sc = fuzz.token_set_ratio(q, r.title.lower())
        if sc > best:
            best, pick = sc, r
    if pick is None or best < 85:
        return None
    t = pick.title
    if pick.status == "done":
        when = f", {_label(pick.completed_at, now)}" if pick.completed_at else ""
        return IntentAnswer(f"Yes: “{t}” is marked done{when}.", [pick.id])
    if pick.status == "dropped":
        return IntentAnswer(f"No: “{t}” was dropped.", [pick.id])
    due = f", due {_label(pick.due_at, now)}" if pick.due_at else ""
    return IntentAnswer(f"Not yet: “{t}” is still open{due}.", [pick.id])


def _spent(session, qi, now):
    from io_assistant.query.profile import second_person
    from io_assistant.resolve.dates import ground
    phrase = re.sub(r"^(?:on|in|over)\s+", "", (qi.entity or "").strip(), flags=re.I)
    r = ground(phrase, now, past=True) if phrase else None
    if r is None or not r.ok or r.value is None:
        return None                              # "on groceries": not a date
    lo = start_of_day(r.value)
    hi = start_of_day(r.end or r.value) + timedelta(days=1)
    rows = session.execute(select(m.Record).where(
        m.Record.kind.in_(("expense", "purchase", "payment", "spend")),
        m.Record.occurred_at >= lo, m.Record.occurred_at < hi).order_by(m.Record.occurred_at)).scalars().all()
    if not rows:
        return IntentAnswer(f"I don't have any spending noted for {phrase}.", [])
    return IntentAnswer(f"For {phrase}:\n" + "\n".join(f"- {second_person(x.title)}" for x in rows), [x.id for x in rows])


def answer_intent(session, qi: QueryIntent, now: datetime, *, resolver=None) -> IntentAnswer | None:
    if qi.name == "did_i":
        return _status_of(session, qi, now)
    if qi.name == "spent":
        return _spent(session, qi, now)
    if qi.name in ("list", "count_list"):
        return _list_items(session, qi, now, qi.name == "count_list")
    if qi.name == "tasks":
        return _tasks(session, qi, now)
    if qi.name == "count_tasks":
        return _count(session, qi, now)
    if qi.name == "agenda":
        return _agenda(session, qi, now)
    if qi.name == "birthdays":
        return _birthdays(session, qi, now)
    return _last_seen(session, qi, now, resolver)
