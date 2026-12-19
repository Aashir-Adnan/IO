"""Dates the user sees are in their local zone, never Postgres' UTC; and what
persist_store writes keeps the day/time/range the user said, even when the
model drops it. Two zones on either side of UTC."""
import datetime as dt
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from tests.conftest import requires_db
from io_assistant.db import models as m
from io_assistant.models_domain import ExtractionResult, ExtractedRecord, RecordCard
from io_assistant.persist.writer import persist_store
from io_assistant.resolve.resolver import EntityResolver

ZONES = ["America/New_York", "Asia/Kolkata"]


@pytest.fixture(params=ZONES)
def zone(request, monkeypatch):
    monkeypatch.setenv("TZ", request.param)
    return ZoneInfo(request.param)


class StubEmbedder:
    def embed_one(self, t):
        return [0.0] * 768

    def embed(self, ts):
        return [self.embed_one(t) for t in ts]


def _utt(db, now):
    u = m.Utterance(text="s", source="text", captured_at=now)
    db.add(u)
    db.flush()
    return u


def _reload(db, rid):
    """Read the row back from Postgres (as the app does on the next request)."""
    db.expire_all()
    return db.get(m.Record, rid)


def _store(db, config, utterance, rec, now):
    out = persist_store(
        db, StubEmbedder(), EntityResolver(db, StubEmbedder(), config.resolver),
        utterance_text=utterance, source="text", captured_at=now,
        extraction=ExtractionResult(records=[rec]), now=now,
        confidence_gate=config.resolver.confidence_gate_threshold)
    assert not out.gated, out.gate_reasons
    return _reload(db, out.record_ids[0])


# --- persist keeps what the user said ------------------------------------------

@requires_db
def test_dropped_due_day_is_recovered(db, config, zone):
    now = dt.datetime(2026, 12, 14, 9, tzinfo=zone)
    r = _store(db, config, "Remind me to call Mom on Sunday",
               ExtractedRecord(kind="task", title="call Mom", confidence=0.9), now)
    assert r.due_at.astimezone(zone) == dt.datetime(2026, 12, 20, 12, tzinfo=zone)


@requires_db
def test_dropped_time_is_recovered_and_a_task_when_is_its_due(db, config, zone):
    now = dt.datetime(2026, 12, 14, 9, tzinfo=zone)
    r = _store(db, config, "Book the dentist for Wednesday at 10am",
               ExtractedRecord(kind="task", title="book dentist",
                               when_phrase="Wednesday", confidence=0.9), now)
    assert r.occurred_at is None
    assert r.due_at.astimezone(zone) == dt.datetime(2026, 12, 16, 10, tzinfo=zone)


@requires_db
def test_past_tense_weekday_is_the_last_one(db, config, zone):
    now = dt.datetime(2026, 12, 14, 9, tzinfo=zone)
    r = _store(db, config, "I had coffee with Maya on Saturday",
               ExtractedRecord(kind="event", title="coffee with Maya",
                               when_phrase="Saturday", confidence=0.9), now)
    assert r.occurred_at.astimezone(zone).date() == dt.date(2026, 12, 12)


@requires_db
def test_range_is_stored_with_an_end(db, config, zone):
    now = dt.datetime(2026, 12, 14, 9, tzinfo=zone)
    r = _store(db, config, "I'm on vacation from March 6th to March 12th 2027",
               ExtractedRecord(kind="event", title="vacation",
                               when_phrase="from March 6th to March 12th 2027",
                               confidence=0.9), now)
    assert r.occurred_at.astimezone(zone).date() == dt.date(2027, 3, 6)
    assert r.ends_at.astimezone(zone).date() == dt.date(2027, 3, 12)


@requires_db
def test_month_only_keeps_month_precision(db, config, zone):
    now = dt.datetime(2026, 12, 14, 9, tzinfo=zone)
    r = _store(db, config, "Renew my passport in November",
               ExtractedRecord(kind="task", title="renew passport",
                               due_phrase="in November", confidence=0.9), now)
    assert r.due_at.astimezone(zone).date() == dt.date(2027, 11, 1)
    assert r.attributes.get("date_precision") == "month"


@requires_db
def test_task_done_in_the_past_keeps_when(db, config, zone):
    now = dt.datetime(2026, 12, 14, 9, tzinfo=zone)
    r = _store(db, config, "Finished the report on Friday",
               ExtractedRecord(kind="task", title="finish the report", status="done",
                               when_phrase="Friday", confidence=0.9), now)
    assert r.occurred_at.astimezone(zone).date() == dt.date(2026, 12, 11)
    assert r.due_at is None


# --- every display path is local -----------------------------------------------

@requires_db
def test_engine_sessions_speak_the_local_zone(monkeypatch):
    import os
    from io_assistant.db.base import make_engine
    monkeypatch.setenv("TZ", "Asia/Kolkata")
    eng = make_engine(os.environ["IO_TEST_DATABASE_URL"])
    with eng.connect() as c:
        assert c.execute(text("SHOW TIME ZONE")).scalar() == "Asia/Kolkata"
    eng.dispose()


@requires_db
def test_pending_tasks_group_and_label_by_local_day(db, zone):
    from io_assistant.widgets.tasks import pending_tasks
    now = dt.datetime(2026, 12, 14, 18, 0, tzinfo=zone)
    u = _utt(db, now)
    due = dt.datetime(2026, 12, 14, 22, 0, tzinfo=zone).astimezone(dt.timezone.utc)
    db.add(m.Record(kind="task", title="dry cleaning", status="open", due_at=due,
                    attributes={}, source_utterance_id=u.id))
    db.flush()
    db.expire_all()
    (t,) = pending_tasks(db, now.astimezone(dt.timezone.utc))
    assert t["group"] == "today"
    assert t["due_label"] == "Today 22:00"
    assert t["due_at"].startswith("2026-12-14T22:00")


@requires_db
def test_standby_next_up_chip_is_local(db, config, zone):
    from io_assistant.service.panels import standby_panel
    from io_assistant.resolve.dates import local_now
    when = (local_now() + dt.timedelta(days=2)).replace(hour=17, minute=0, second=0, microsecond=0)
    u = _utt(db, when)
    db.add(m.Record(kind="task", title="dry cleaning", status="open",
                    due_at=when.astimezone(dt.timezone.utc), attributes={},
                    source_utterance_id=u.id))
    db.flush()
    db.expire_all()
    chips = standby_panel(db, config, 0)["chips"]
    assert any(c["text"] == f"dry cleaning, {when.strftime('%a')} 17:00" for c in chips), chips


def test_due_label_is_local_with_time(zone):
    from io_assistant.query.respond import _due_label
    now = dt.datetime(2026, 12, 14, 9, tzinfo=zone)
    due = dt.datetime(2026, 12, 16, 10, tzinfo=zone).astimezone(dt.timezone.utc)
    assert _due_label(due, now) == "Wed 10:00"
    noonish = dt.datetime(2026, 12, 15, 12, tzinfo=zone).astimezone(dt.timezone.utc)
    assert _due_label(noonish, now) == "tomorrow"
    bare = dt.datetime(2026, 12, 14, 0, tzinfo=zone).astimezone(dt.timezone.utc)
    assert _due_label(bare, now) == "today"


def test_rows_to_json_when_is_local(zone):
    from types import SimpleNamespace
    from io_assistant.query.respond import rows_to_json
    due = dt.datetime(2026, 12, 16, 10, tzinfo=zone)
    obj = SimpleNamespace(title="dentist", occurred_at=None,
                          due_at=due.astimezone(dt.timezone.utc), ends_at=None,
                          body=None, status="open", attributes={})
    (row,) = rows_to_json([SimpleNamespace(obj=obj, target_type="record")],
                          now=dt.datetime(2026, 12, 14, 9, tzinfo=zone))
    assert row["when"] == due.isoformat()


def test_record_card_dates_are_local(zone):
    due = dt.datetime(2026, 12, 16, 10, tzinfo=zone)
    card = RecordCard(record_id=1, kind="task", title="x",
                      due=due.astimezone(dt.timezone.utc))
    assert card.due.isoformat() == due.isoformat()
    assert card.model_dump(mode="json")["due"].startswith("2026-12-16T10:00")


@requires_db
def test_acknowledge_summary_is_local_with_time(db, zone):
    from io_assistant.extract.acknowledge import build_fact_list
    from types import SimpleNamespace
    now = dt.datetime(2026, 12, 14, 9, tzinfo=zone)
    u = _utt(db, now)
    due = dt.datetime(2026, 12, 15, 1, 30, tzinfo=zone)   # a different UTC date east of UTC
    r = m.Record(kind="task", title="flight", status="open",
                 due_at=due.astimezone(dt.timezone.utc), attributes={},
                 source_utterance_id=u.id)
    db.add(r)
    db.flush()
    db.expire_all()
    s = build_fact_list(db, SimpleNamespace(record_ids=[r.id]), None, now)
    assert "when 2026-12-15 01:30" in s


@requires_db
def test_record_brief_is_local_and_carries_the_range(db, zone):
    from io_assistant.service.panels import record_brief
    now = dt.datetime(2026, 12, 14, 9, tzinfo=zone)
    u = _utt(db, now)
    start = dt.datetime(2027, 3, 6, 12, tzinfo=zone)
    end = dt.datetime(2027, 3, 12, 12, tzinfo=zone)
    r = m.Record(kind="event", title="vacation", occurred_at=start, ends_at=end,
                 attributes={}, source_utterance_id=u.id)
    db.add(r)
    db.flush()
    db.expire_all()
    b = record_brief(db, db.get(m.Record, r.id))
    assert b["when"] == start.isoformat() and b["ends"] == end.isoformat()


def test_due_label_for_month_and_week_precision(zone):
    from io_assistant.query.respond import _due_label
    now = dt.datetime(2026, 12, 14, 9, tzinfo=zone)
    nov = dt.datetime(2027, 11, 1, 12, tzinfo=zone)
    assert _due_label(nov, now, "month") == "Nov 2027"
    week = dt.datetime(2026, 12, 21, 12, tzinfo=zone)
    assert _due_label(week, now, "week") == "week of 21 Dec"


@requires_db
def test_pending_tasks_label_month_precision(db, zone):
    from io_assistant.widgets.tasks import pending_tasks
    now = dt.datetime(2026, 12, 14, 9, tzinfo=zone)
    u = _utt(db, now)
    db.add(m.Record(kind="task", title="renew passport", status="open",
                    due_at=dt.datetime(2027, 11, 1, 12, tzinfo=zone),
                    attributes={"date_precision": "month"}, source_utterance_id=u.id))
    db.flush()
    (t,) = pending_tasks(db, now)
    assert t["due_label"] == "Nov 2027"


@requires_db
def test_standby_chip_for_a_day_has_no_clock(db, config, zone):
    from io_assistant.service.panels import standby_panel
    from io_assistant.resolve.dates import local_now
    when = (local_now() + dt.timedelta(days=2)).replace(hour=12, minute=0, second=0, microsecond=0)
    u = _utt(db, when)
    db.add(m.Record(kind="task", title="call Mom", status="open",
                    due_at=when.astimezone(dt.timezone.utc), attributes={},
                    source_utterance_id=u.id))
    db.flush()
    chips = standby_panel(db, config, 0)["chips"]
    assert any(c["text"] == f"call Mom, {when.strftime('%a')}" for c in chips), chips


@requires_db
def test_acknowledge_summary_says_the_month(db, zone):
    from types import SimpleNamespace
    from io_assistant.extract.acknowledge import build_fact_list
    now = dt.datetime(2026, 12, 14, 9, tzinfo=zone)
    u = _utt(db, now)
    r = m.Record(kind="task", title="renew passport", status="open",
                 due_at=dt.datetime(2027, 11, 1, 12, tzinfo=zone),
                 ends_at=dt.datetime(2027, 11, 30, 12, tzinfo=zone),
                 attributes={"date_precision": "month"}, source_utterance_id=u.id)
    db.add(r)
    db.flush()
    s = build_fact_list(db, SimpleNamespace(record_ids=[r.id]), None, now)
    assert "when November 2027" in s and "until" not in s
