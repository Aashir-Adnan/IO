import datetime as dt

import pytest

from tests.conftest import requires_db
from io_assistant.persist.writer import persist_store, PersistError
from io_assistant.resolve.resolver import EntityResolver
from io_assistant.models_domain import (
    ExtractionResult, ExtractedPerson, ExtractedPlace, ExtractedItem,
    ExtractedRecord, ExtractedOccasion, ExtractedCollection)
from io_assistant.db import models as m


class StubEmbedder:
    def __init__(self, mapping=None):
        self.mapping = mapping or {}

    def embed_one(self, t):
        return self.mapping.get(t, [0.0] * 768)

    def embed(self, ts):
        return [self.embed_one(t) for t in ts]


NOW = dt.datetime(2026, 9, 7, 18, 0, tzinfo=dt.timezone.utc)


def _arcadian() -> ExtractionResult:
    return ExtractionResult(
        people=[ExtractedPerson(name="Nafay", confidence=0.95),
                ExtractedPerson(name="Eelian", confidence=0.9)],
        places=[ExtractedPlace(name="Arcadian", confidence=0.9)],
        occasions=[ExtractedOccasion(name="Nafay and Eelian's birthday", date_phrase=None, confidence=0.8)],
        records=[ExtractedRecord(kind="event", domain="social",
                                 title="went out to eat", when_phrase="today",
                                 people=["Nafay", "Eelian"], places=["Arcadian"],
                                 occasions=["Nafay and Eelian's birthday"],
                                 attributes={"meal": "dinner"}, confidence=0.9)])


@requires_db
def test_persists_record_with_links(db, config):
    res = EntityResolver(db, StubEmbedder(), config.resolver)
    out = persist_store(db, StubEmbedder(), res,
        utterance_text="I went out with Nafay to eat at Arcadian for his and Eelian's birthday",
        source="text", captured_at=NOW, extraction=_arcadian(), now=NOW,
        confidence_gate=config.resolver.confidence_gate_threshold)
    assert not out.gated and len(out.record_ids) == 1
    rec = db.get(m.Record, out.record_ids[0])
    assert rec.kind == "event" and rec.attributes["meal"] == "dinner"
    assert rec.occurred_at.date() == dt.date(2026, 9, 7)
    assert db.query(m.RecordPerson).filter_by(record_id=rec.id).count() == 2
    assert db.query(m.RecordPlace).filter_by(record_id=rec.id).count() == 1
    assert db.query(m.RecordOccasion).filter_by(record_id=rec.id).count() == 1
    assert db.query(m.Person).filter(m.Person.canonical_name.in_(["Nafay", "Eelian"])).count() == 2
    assert len(out.new_entities) == 3


@requires_db
def test_arbitrary_kind_record(db, config):
    ext = ExtractionResult(records=[ExtractedRecord(
        kind="Gym Session", domain="fitness", title="leg day",
        body="squats 100kg", when_phrase="today", confidence=0.9)])
    out = persist_store(db, StubEmbedder(),
        EntityResolver(db, StubEmbedder(), config.resolver),
        utterance_text="did leg day, squats up to 100", source="text", captured_at=NOW,
        extraction=ext, now=NOW, confidence_gate=0.6)
    rec = db.get(m.Record, out.record_ids[0])
    assert rec.kind == "gym_session"
    assert rec.domain == "other"


@requires_db
def test_low_confidence_gates_and_keeps_only_utterance(db, config):
    ext = _arcadian()
    ext.records[0].confidence = 0.3
    out = persist_store(db, StubEmbedder(),
        EntityResolver(db, StubEmbedder(), config.resolver),
        utterance_text="mumble arcadian something", source="text", captured_at=NOW,
        extraction=ext, now=NOW, confidence_gate=0.6)
    assert out.gated and "low confidence" in " ".join(out.gate_reasons).lower()
    assert db.query(m.Record).count() == 0
    assert db.get(m.Utterance, out.utterance_id) is not None


@requires_db
def test_confirmed_bypasses_gate(db, config):
    ext = _arcadian()
    ext.records[0].confidence = 0.3
    out = persist_store(db, StubEmbedder(),
        EntityResolver(db, StubEmbedder(), config.resolver),
        utterance_text="x", source="text", captured_at=NOW, extraction=ext, now=NOW,
        confidence_gate=0.6, confirmed=True)
    assert not out.gated and len(out.record_ids) == 1


@requires_db
def test_ambiguous_entity_gates(db, config):
    db.add(m.Person(canonical_name="Jonathan", aliases=[], embedding=[1.0] + [0.0] * 767))
    db.flush()
    emb = StubEmbedder({"Jon": [1.0] + [0.0] * 767})
    ext = ExtractionResult(
        people=[ExtractedPerson(name="Jon", confidence=0.95)],
        records=[ExtractedRecord(kind="note", domain="social", title="saw Jon",
                                 when_phrase="today", people=["Jon"], confidence=0.9)])
    out = persist_store(db, emb, EntityResolver(db, emb, config.resolver),
        utterance_text="ran into Jon", source="text", captured_at=NOW,
        extraction=ext, now=NOW, confidence_gate=0.6)
    assert out.gated and "ambiguous" in " ".join(out.gate_reasons).lower()
    assert db.query(m.Record).count() == 0


class FailingEmbedder:
    """Succeeds on the first embed_one call, raises on the second."""

    def __init__(self):
        self.calls = 0

    def embed_one(self, t):
        self.calls += 1
        if self.calls >= 2:
            raise RuntimeError("boom")
        return [0.0] * 768

    def embed(self, ts):
        return [self.embed_one(t) for t in ts]


@requires_db
def test_write_failure_keeps_only_utterance_and_raises(db, config):
    text = "I went out with Nafay to eat at Arcadian for his and Eelian's birthday"
    res = EntityResolver(db, StubEmbedder(), config.resolver)
    with pytest.raises(PersistError):
        persist_store(db, FailingEmbedder(), res,
            utterance_text=text, source="text", captured_at=NOW,
            extraction=_arcadian(), now=NOW,
            confidence_gate=config.resolver.confidence_gate_threshold)
    assert db.query(m.Record).count() == 0
    assert db.query(m.Person).filter(
        m.Person.canonical_name.in_(["Nafay", "Eelian"])).count() == 0
    assert db.query(m.Utterance).filter_by(text=text).count() == 1


@requires_db
def test_ambiguous_entity_confirmed_uses_candidate(db, config):
    """Confirming an ambiguity gate means 'yes, that candidate' — it must
    accept the suggestion, not create the duplicate the gate prevents."""
    jonathan = m.Person(canonical_name="Jonathan", aliases=[],
                        embedding=[1.0] + [0.0] * 767)
    db.add(jonathan)
    db.flush()
    emb = StubEmbedder({"Jon": [1.0] + [0.0] * 767})
    ext = ExtractionResult(
        people=[ExtractedPerson(name="Jon", confidence=0.95)],
        records=[ExtractedRecord(kind="note", domain="social", title="saw Jon",
                                 when_phrase="today", people=["Jon"], confidence=0.9)])
    out = persist_store(db, emb, EntityResolver(db, emb, config.resolver),
        utterance_text="ran into Jon", source="text", captured_at=NOW,
        extraction=ext, now=NOW, confidence_gate=0.6, confirmed=True)
    assert not out.gated and len(out.record_ids) == 1
    assert out.new_entities == []
    assert db.query(m.Person).filter_by(canonical_name="Jon").count() == 0
    links = db.query(m.RecordPerson).filter_by(record_id=out.record_ids[0]).all()
    assert [l.person_id for l in links] == [jonathan.id]


@requires_db
def test_repeated_name_in_extraction_creates_one_entity(db, config):
    """A name repeated (in any casing) within one extraction must resolve and
    create exactly once — no orphaned duplicate rows."""
    ext = ExtractionResult(
        people=[ExtractedPerson(name="Nafay", confidence=0.9),
                ExtractedPerson(name="Nafay", confidence=0.9),
                ExtractedPerson(name="nafay", confidence=0.9)],
        records=[ExtractedRecord(kind="note", domain="social", title="saw Nafay",
                                 when_phrase="today", people=["Nafay"],
                                 confidence=0.9)])
    out = persist_store(db, StubEmbedder(),
        EntityResolver(db, StubEmbedder(), config.resolver),
        utterance_text="ran into Nafay", source="text", captured_at=NOW,
        extraction=ext, now=NOW, confidence_gate=0.6)
    assert not out.gated and len(out.record_ids) == 1
    assert db.query(m.Person).filter_by(canonical_name="Nafay").count() == 1
    assert db.query(m.Person).count() == 1
    assert out.new_entities == [("person", "Nafay")]
    assert db.query(m.RecordPerson).filter_by(record_id=out.record_ids[0]).count() == 1


@requires_db
def test_record_only_person_still_links(db, config):
    """A person named only inside rec.people (not the top-level people[]) must
    still be resolved and linked, not silently dropped."""
    ext = ExtractionResult(records=[ExtractedRecord(
        kind="event", title="lunch", when_phrase="today",
        people=["Sana"], confidence=0.9)])
    out = persist_store(db, StubEmbedder(),
        EntityResolver(db, StubEmbedder(), config.resolver),
        utterance_text="lunch with Sana", source="text", captured_at=NOW,
        extraction=ext, now=NOW, confidence_gate=0.6)
    rid = out.record_ids[0]
    assert db.query(m.RecordPerson).filter_by(record_id=rid).count() == 1
    assert db.query(m.Person).filter_by(canonical_name="Sana").count() == 1


@requires_db
def test_record_item_link_persists(db, config):
    ext = ExtractionResult(
        items=[ExtractedItem(name="drill", aliases=[], confidence=0.9)],
        records=[ExtractedRecord(kind="task", title="return the drill",
                                 items=["drill"], confidence=0.9)])
    out = persist_store(db, StubEmbedder(),
        EntityResolver(db, StubEmbedder(), config.resolver),
        utterance_text="return the drill", source="text", captured_at=NOW,
        extraction=ext, now=NOW, confidence_gate=0.6)
    rid = out.record_ids[0]
    assert db.query(m.RecordItem).filter_by(record_id=rid).count() == 1


def _persist_rec(db, config, rec, utterance="x"):
    return persist_store(
        db, StubEmbedder(),
        EntityResolver(db, StubEmbedder(), config.resolver),
        utterance_text=utterance, source="text", captured_at=NOW,
        extraction=ExtractionResult(records=[rec]), now=NOW,
        confidence_gate=config.resolver.confidence_gate_threshold)


@requires_db
def test_bare_task_defaults_to_due_today(db, config):
    from io_assistant.resolve.dates import start_of_day
    out = _persist_rec(db, config, ExtractedRecord(
        kind="task", title="call the dentist", confidence=0.9))
    assert not out.gated
    rec = db.get(m.Record, out.record_ids[0])
    assert rec.due_at == start_of_day(NOW)
    assert rec.occurred_at is None
    assert rec.status == "open"


@requires_db
def test_someday_task_stays_dateless(db, config):
    out = _persist_rec(db, config, ExtractedRecord(
        kind="task", title="learn the cello", when_phrase="someday",
        confidence=0.9))
    assert not out.gated
    rec = db.get(m.Record, out.record_ids[0])
    assert rec.due_at is None


@requires_db
def test_non_task_kind_is_never_defaulted(db, config):
    out = _persist_rec(db, config, ExtractedRecord(
        kind="gym_session", title="leg day", confidence=0.9))
    rec = db.get(m.Record, out.record_ids[0])
    assert rec.due_at is None and rec.occurred_at is None


@requires_db
def test_recurring_chore_is_not_defaulted_to_due_today(db, config):
    out = _persist_rec(db, config, ExtractedRecord(
        kind="chore", title="take out the trash",
        recurrence_phrase="every Monday", confidence=0.9))
    rec = db.get(m.Record, out.record_ids[0])
    assert rec.due_at is None
    assert rec.recurrence_rule == "FREQ=WEEKLY;BYDAY=MO"


@requires_db
def test_task_with_explicit_due_phrase_keeps_it(db, config):
    from io_assistant.resolve.dates import start_of_day
    out = _persist_rec(db, config, ExtractedRecord(
        kind="task", title="file taxes", due_phrase="tomorrow", confidence=0.9))
    rec = db.get(m.Record, out.record_ids[0])
    assert rec.due_at is not None and rec.due_at != start_of_day(NOW)


@requires_db
def test_storing_a_watchlist_item_registers_the_collection(db, config):
    """A record with a proposed collection descriptor: the writer upserts the
    collections row (Task 16's upsert_collection) with example_record_id set
    to the new record, and — since the proposal says checkable — the record's
    status defaults to "open"."""
    out = _persist_rec(db, config, ExtractedRecord(
        kind="watchlist", title="Oppenheimer", confidence=0.9,
        collection=ExtractedCollection(name="watchlist", item_noun="movie",
            synonyms=["movies to watch"], checkable=True)))
    assert not out.gated
    row = db.get(m.Record, out.record_ids[0])
    assert row.status == "open"
    c = db.query(m.Collection).filter_by(kind_slug="watchlist").one()
    assert c.example_record_id == row.id


@requires_db
def test_second_item_in_a_known_checkable_collection_also_defaults_open(db, config):
    """Once a collection is registered as checkable, later items whose
    extraction omits the collection descriptor (the model only proposes it on
    the first item of a list) still default to status="open" via
    checkable_kinds(session)."""
    db.add(m.Collection(kind_slug="watchlist", name="watchlist",
                        synonyms=["watchlist", "movies to watch"],
                        field_hint={"checkable": True}))
    db.flush()
    out = _persist_rec(db, config, ExtractedRecord(
        kind="watchlist", title="Dune Part Two", confidence=0.9))
    assert not out.gated
    row = db.get(m.Record, out.record_ids[0])
    assert row.status == "open"


@requires_db
def test_unreadable_recurrence_is_stored_without_a_rule(db, config):
    ext = ExtractionResult(records=[ExtractedRecord(
        kind="chore", title="water plants",
        recurrence_phrase="whenever the soil looks dry", confidence=0.9)])
    out = persist_store(db, StubEmbedder(),
        EntityResolver(db, StubEmbedder(), config.resolver),
        utterance_text="water the plants when dry", source="text", captured_at=NOW,
        extraction=ext, now=NOW, confidence_gate=0.6)
    assert out.gated is False and len(out.record_ids) == 1
    assert out.undated == ["whenever the soil looks dry"]
    assert db.get(m.Record, out.record_ids[0]).recurrence_rule is None


@requires_db
@pytest.mark.parametrize("phrase", ["when I leave the office", "after lunch", "on the way home",
                                    "24 hours before my flight", "when I'm next in town"])
def test_ungroundable_date_stores_the_task_undated(db, config, phrase):
    ext = ExtractionResult(records=[ExtractedRecord(kind="task", title="grab the umbrella", status="open",
                                                    due_phrase=phrase, confidence=0.9)])
    out = persist_store(db, StubEmbedder(), EntityResolver(db, StubEmbedder(), config.resolver),
                        utterance_text=f"remind me {phrase} to grab the umbrella", source="text",
                        captured_at=NOW, extraction=ext, now=NOW, confidence_gate=0.6)
    assert not out.gated and len(out.record_ids) == 1 and out.undated == [phrase]
    assert db.get(m.Record, out.record_ids[0]).due_at is None


@requires_db
def test_created_lists_every_new_row_id(db, config):
    """Provenance for imports: every row persist_store created, by table."""
    res = EntityResolver(db, StubEmbedder(), config.resolver)
    out = persist_store(db, StubEmbedder(), res,
        utterance_text="x", source="text", captured_at=NOW, extraction=_arcadian(),
        now=NOW, confidence_gate=config.resolver.confidence_gate_threshold)
    tables = sorted(t for t, _ in out.created)
    assert tables == ["occasions", "people", "people", "places", "records"]
    assert ("records", out.record_ids[0]) in out.created
    pid = db.query(m.Person.id).filter_by(canonical_name="Nafay").scalar()
    assert ("people", pid) in out.created

    again = persist_store(db, StubEmbedder(), res,
        utterance_text="x", source="text", captured_at=NOW, extraction=_arcadian(),
        now=NOW, confidence_gate=config.resolver.confidence_gate_threshold)
    assert [t for t, _ in again.created] == ["records"]   # entities reused, not new


@requires_db
def test_two_names_for_one_entity_link_once(db, config):
    """'Detroit' and 'Detroit area' resolve to the same place: one link, no crash."""
    res = EntityResolver(db, StubEmbedder(), config.resolver)
    ext = ExtractionResult(
        places=[ExtractedPlace(name="Detroit", confidence=0.9)],
        records=[ExtractedRecord(kind="fact", title="hybrid near Detroit",
                                 places=["Detroit", "Detroit area", "detroit"], confidence=1.0)])
    out = persist_store(db, StubEmbedder(), res, utterance_text="x", source="text",
                        captured_at=NOW, extraction=ext, now=NOW,
                        confidence_gate=config.resolver.confidence_gate_threshold, confirmed=True)
    assert db.query(m.RecordPlace).filter_by(record_id=out.record_ids[0]).count() == 1


@requires_db
def test_repeat_in_a_date_slot_is_a_recurrence_not_a_gate(db, config):
    out = _persist_rec(db, config, ExtractedRecord(
        kind="task", title="check email", when_phrase="every weekday at 9",
        confidence=0.9), "Remind me every weekday at 9 to check email")
    assert not out.gated
    rec = db.get(m.Record, out.record_ids[0])
    assert rec.recurrence_rule == "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
    assert rec.due_at is None


@requires_db
def test_dropped_repeat_is_recovered_from_the_utterance(db, config):
    out = _persist_rec(db, config, ExtractedRecord(
        kind="task", title="send Dan a card", due_phrase="March 3rd",
        confidence=0.9), "Remind me yearly on March 3rd to send Dan a card")
    rec = db.get(m.Record, out.record_ids[0])
    assert rec.recurrence_rule == "FREQ=YEARLY;BYMONTH=3;BYMONTHDAY=3"
    assert rec.due_at is not None


@requires_db
def test_event_conditioned_reminder_is_stored_dateless(db, config):
    out = _persist_rec(db, config, ExtractedRecord(
        kind="task", title="get batteries", when_phrase="next time I go for groceries",
        confidence=0.9), "Next time I go for groceries remind me to get batteries")
    assert not out.gated
    assert db.get(m.Record, out.record_ids[0]).due_at is None


@requires_db
def test_foreign_tomorrow_stores(db, config):
    out = _persist_rec(db, config, ExtractedRecord(
        kind="task", title="comprar leche", due_phrase="mañana",
        confidence=0.9), "Recuérdame comprar leche mañana")
    assert not out.gated


@requires_db
def test_one_off_month_end_in_recurrence_slot_is_a_due_date(db, config):
    out = _persist_rec(db, config, ExtractedRecord(
        kind="task", title="pay rent", recurrence_phrase="on the last day of the month",
        confidence=0.9), "Remind me on the last day of the month to pay rent")
    assert not out.gated
    rec = db.get(m.Record, out.record_ids[0])
    assert rec.recurrence_rule is None and rec.due_at.date() == dt.date(2026, 9, 30)
