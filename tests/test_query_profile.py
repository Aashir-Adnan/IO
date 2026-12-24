"""query/profile.py: what IO knows about a person / place / item, as a
template over SQL (no model, no raw timestamps)."""
import datetime as dt

from tests.conftest import requires_db
from io_assistant.db import models as m
from io_assistant.query.memory_route import KnownEntity
from io_assistant.query.profile import profile_answer

NOW = dt.datetime(2026, 12, 14, 12, 0, tzinfo=dt.timezone.utc)


def _seed_maya(db):
    u = m.Utterance(text="x", source="text", captured_at=NOW)
    db.add(u)
    db.flush()
    maya = m.Person(canonical_name="Maya", aliases=[])
    lisbon = m.Place(name="Lisbon", aliases=[])
    db.add_all([maya, lisbon])
    db.flush()

    def rec(title, **kw):
        r = m.Record(kind=kw.pop("kind", "fact"), domain=kw.pop("domain", "social"),
                     title=title, attributes={}, source_utterance_id=u.id, **kw)
        db.add(r)
        db.flush()
        db.add(m.RecordPerson(record_id=r.id, person_id=maya.id))
        return r

    rec("Maya is my sister")
    rec("Maya lives in Lisbon")
    rec("Maya works at a design studio")
    trip = rec("Trip to Lisbon with Maya", kind="event",
               occurred_at=NOW - dt.timedelta(days=10))
    db.add(m.RecordPlace(record_id=trip.id, place_id=lisbon.id))
    rec("Coffee with Maya", kind="event", occurred_at=NOW - dt.timedelta(days=1))
    rec("Call Maya about the flat", kind="task", status="open",
        due_at=NOW + dt.timedelta(days=2))
    bday = m.Occasion(name="Maya's birthday", date=dt.date(1996, 3, 14))
    db.add(bday)
    db.flush()
    db.add(m.OccasionPerson(occasion_id=bday.id, person_id=maya.id))
    # a record that only mentions her by name, not linked
    db.add(m.Record(kind="fact", domain="social", title="Got Maya a scarf for Eid",
                    attributes={}, source_utterance_id=u.id))
    db.flush()
    return maya, lisbon


@requires_db
def test_who_is_maya_summarises_without_timestamps(db):
    maya, _ = _seed_maya(db)
    ent = KnownEntity("person", maya.id, "Maya")
    ans = profile_answer(db, ent.name, ent, NOW)
    t = ans.text
    assert t.startswith("Here's what I have on Maya")
    assert "Maya is your sister" in t          # first person flipped to second
    assert "lives in Lisbon" in t and "design studio" in t
    assert "Coffee with Maya, yesterday" in t
    assert "Trip to Lisbon with Maya" in t
    assert "Call Maya about the flat" in t
    assert "Birthday: 14 March" in t
    assert "scarf" in t                         # name mention, not only links
    assert "2026-" not in t and "T12:" not in t and "timestamp" not in t
    assert ans.record_ids


@requires_db
def test_focused_question_answers_only_the_matching_facts(db):
    maya, _ = _seed_maya(db)
    ent = KnownEntity("person", maya.id, "Maya")
    t = profile_answer(db, "Maya", ent, NOW,
                       question="Where does Maya live and work?").text
    assert "lives in Lisbon" in t and "design studio" in t
    assert "sister" not in t and "Coffee" not in t

    t = profile_answer(db, "Maya", ent, NOW, question="Where does Maya work now?").text
    assert "design studio" in t and "Lisbon" not in t

    t = profile_answer(db, "Maya", ent, NOW, question="When is Maya's birthday?").text
    assert "14 March" in t and "Coffee" not in t


@requires_db
def test_focus_with_no_match_says_so_then_the_whole_summary(db):
    # round 3: an attribute IO has no line for is answered "I don't have that" first
    maya, _ = _seed_maya(db)
    ent = KnownEntity("person", maya.id, "Maya")
    t = profile_answer(db, "Maya", ent, NOW, question="Is Maya vegetarian?").text
    assert t.startswith("I don't have that for Maya.") and "Trip to Lisbon" in t
    t = profile_answer(db, "Maya", ent, NOW, question="What colour is Maya's front door?").text
    assert t.startswith("I don't have that for Maya.")
    t = profile_answer(db, "Maya", ent, NOW, question="What's Maya been up to lately?").text
    assert not t.startswith("I don't have that")


@requires_db
def test_place_profile(db):
    _, lisbon = _seed_maya(db)
    ent = KnownEntity("place", lisbon.id, "Lisbon")
    t = profile_answer(db, "Lisbon", ent, NOW).text
    assert "Trip to Lisbon with Maya" in t and "lives in Lisbon" in t


@requires_db
def test_nothing_known(db):
    p = m.Person(canonical_name="Omar", aliases=[])
    db.add(p)
    db.flush()
    ent = KnownEntity("person", p.id, "Omar")
    assert profile_answer(db, "Omar", ent, NOW).text == "I don't have anything on Omar yet."
    assert profile_answer(db, "Zara Khan", None, NOW).text == (
        "I don't have anything on Zara Khan yet.")


@requires_db
def test_person_notes_are_part_of_who_is(db):
    u = m.Utterance(text="x", source="text", captured_at=NOW)
    db.add(u); db.flush()
    dan = m.Person(canonical_name="Dan Okafor", aliases=[], notes="college friend, lives in Leeds")
    db.add(dan); db.flush()
    ans = profile_answer(db, "Dan Okafor", KnownEntity("person", dan.id, "Dan Okafor"), NOW)
    assert "college friend" in ans.text.lower() and "Leeds" in ans.text


@requires_db
def test_a_stored_birthday_fact_answers_when_is_the_birthday(db):
    u = m.Utterance(text="x", source="text", captured_at=NOW)
    db.add(u); db.flush()
    dan = m.Person(canonical_name="Dan Okafor", aliases=[])
    db.add(dan); db.flush()
    r = m.Record(kind="fact", domain="social", title="Dan Okafor's birthday is March 3",
                 attributes={}, source_utterance_id=u.id)
    db.add(r); db.flush()
    db.add(m.RecordPerson(record_id=r.id, person_id=dan.id)); db.flush()
    for q in ("When is Dan's birthday?", "wen is dans birthdy"):
        ans = profile_answer(db, "Dan Okafor", KnownEntity("person", dan.id, "Dan Okafor"),
                             NOW, question=q)
        assert "March 3" in ans.text and "December" not in ans.text
