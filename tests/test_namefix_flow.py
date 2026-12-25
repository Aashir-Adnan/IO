"""Name repair through the orchestrator on the real DB: spell-out correction of
the last turn's person, merge, remember + undo, the pending question, and the
voice-path fuzzy repair. FakeBackend stands in for the model only."""
import datetime as dt

import pytest
from sqlalchemy import func, select

from io_assistant.db import models as m
from io_assistant.models_domain import (ExtractedPerson, ExtractedPlace, ExtractedRecord,
                                        ExtractionResult)
from io_assistant.orchestrator import Orchestrator
from io_assistant.resolve.dates import local_tz
from tests.conftest import requires_db

NOW = dt.datetime(2026, 12, 24, 10, 0, tzinfo=local_tz())


@pytest.fixture
def world(db, config, fake_backend, monkeypatch, stub_embedder):
    import io_assistant.orchestrator as orch
    monkeypatch.setattr(orch, "Embedder", lambda cfg: stub_embedder)
    fake_backend.set_intent("store")
    return Orchestrator(config, session_factory=lambda: db, backend=fake_backend), fake_backend, db


def _say(o, text, prev=None, source="text"):
    kw = {"ask": prev.ask} if prev is not None and prev.ask is not None else {}
    return o.handle(text, captured_at=NOW, source=source, **kw)


def _meet(o, be, who="Alamir", title=None):
    be.set_extraction(ExtractionResult(
        people=[ExtractedPerson(name=who, confidence=.9)],
        records=[ExtractedRecord(kind="event", title=title or f"Lunch with {who}", people=[who],
                                 confidence=.9)]))
    return _say(o, f"Lunch with {who} tomorrow")


def _dinner(o, be, place="a neice", person="Areeba"):
    """The user's scenario: one turn creates a place from the misheard span, a
    person and a dinner record."""
    be.set_extraction(ExtractionResult(
        people=[ExtractedPerson(name=person, confidence=.9)],
        places=[ExtractedPlace(name=place, confidence=.9)],
        records=[ExtractedRecord(kind="event", title=f"Dinner at {place} with {person}",
                                 people=[person], places=[place], confidence=.9)]))
    return _say(o, f"I'm having dinner at {place} with {person}")


def _people(db):
    return {p.canonical_name: p for p in db.scalars(select(m.Person))}


def _places(db):
    return {p.name: p for p in db.scalars(select(m.Place))}


def _title(db):
    return db.scalars(select(m.Record)).one().title


@requires_db
def test_single_new_person_close_in_sound_is_renamed_in_place(world):
    o, be, db = world
    _meet(o, be)
    n_rec = db.scalar(select(func.count()).select_from(m.Record))
    res = _say(o, "no, it's A-L A-M-E-E-R")
    people = _people(db)
    assert list(people) == ["Al Ameer"] and people["Al Ameer"].aliases == ["Alamir"]
    assert db.scalar(select(func.count()).select_from(m.Record)) == n_rec
    assert _title(db) == "Lunch with Al Ameer"
    assert 'Changed person "Alamir" -> "Al Ameer"' in res.message and "undo" in res.message


@requires_db
def test_scenario_two_new_entities_asks_and_changes_nothing(world):
    o, be, db = world
    _dinner(o, be)
    res = _say(o, "No its A-L A-M-E-E-R")
    assert "Which one is Al Ameer" in res.message and '"a neice"' in res.message and '"Areeba"' in res.message
    assert list(_places(db)) == ["a neice"] and list(_people(db)) == ["Areeba"]
    assert _title(db) == "Dinner at a neice with Areeba"
    # the answer renames only the place; Areeba and her link stay
    res2 = _say(o, "1" if "1. the place" in res.message else "2", prev=res)
    assert list(_places(db)) == ["Al Ameer"] and list(_people(db)) == ["Areeba"]
    assert _title(db) == "Dinner at Al Ameer with Areeba"
    assert 'Changed place "a neice" -> "Al Ameer". Areeba unchanged.' in res2.message


@requires_db
def test_scenario_undo_restores_exactly(world):
    o, be, db = world
    _dinner(o, be)
    r = _say(o, "No its A-L A-M-E-E-R")
    r = _say(o, "1" if "1. the place" in r.message else "2", prev=r)
    r = _say(o, "undo", prev=r)
    assert "Put back" in r.message
    assert list(_places(db)) == ["a neice"] and _places(db)["a neice"].aliases == []
    assert list(_people(db)) == ["Areeba"] and _title(db) == "Dinner at a neice with Areeba"


@requires_db
def test_single_new_far_in_sound_asks_before_renaming(world):
    o, be, db = world
    _dinner(o, be, person="Areeba")
    db.delete(db.scalars(select(m.Person)).one())      # only the place was new-and-linked
    db.flush()
    r = _say(o, "No its A-L A-M-E-E-R")
    assert r.message.startswith('Is the place "a neice" the one to rename to Al Ameer?')
    assert list(_places(db)) == ["a neice"]
    r2 = _say(o, "yes", prev=r)
    assert list(_places(db)) == ["Al Ameer"] and "Changed place" in r2.message


@requires_db
def test_correction_when_last_turn_created_nothing_asks_and_edits_nothing(world):
    o, be, db = world
    be.set_extraction(ExtractionResult())
    _dinner(o, be)
    be.set_extraction(ExtractionResult(records=[ExtractedRecord(kind="note", title="buy milk", confidence=.9)]))
    _say(o, "buy milk")                       # a later turn: nothing named
    res = _say(o, "spell it A-L A-M-E-E-R")
    assert "haven't changed anything" in res.message and "rename" in res.message
    assert list(_places(db)) == ["a neice"] and list(_people(db)) == ["Areeba"]


@requires_db
def test_two_turns_later_needs_an_explicit_target(world):
    o, be, db = world
    _dinner(o, be)
    be.set_extraction(ExtractionResult(records=[ExtractedRecord(kind="note", title="buy milk", confidence=.9)]))
    _say(o, "buy milk")
    r = _say(o, "rename a neice to A-L A-M-E-E-R")
    assert list(_places(db)) == ["Al Ameer"] and list(_people(db)) == ["Areeba"]
    assert "Changed place" in r.message


@requires_db
def test_an_existing_entity_with_other_records_is_never_renamed(world):
    o, be, db = world
    _meet(o, be, who="Alamir", title="Alamir likes tea")
    _meet(o, be, who="Alamir", title="Lunch with Alamir")       # Alamir now has two records
    # the second turn linked the same person; a third turn names someone new
    _dinner(o, be, place="a neice", person="Alamir")
    r = _say(o, "No its A-L A-M-E-E-R")
    assert "Alamir" in _people(db) and list(_places(db)) == ["a neice"]
    assert "Changed" not in r.message and "Al Ameer" in r.message      # asked about the place only


@requires_db
def test_spelling_that_matches_an_existing_entity_merges_only_after_yes(world):
    o, be, db = world
    db.add(m.Person(canonical_name="Al Ameer", aliases=[]))
    db.flush()
    _meet(o, be)                       # new person "Alamir"
    r = _say(o, "it's spelled Al Ameer")
    assert "existing Al Ameer" in r.message and r.message.endswith("OK?")
    assert set(_people(db)) == {"Al Ameer", "Alamir"}            # nothing moved yet
    r2 = _say(o, "yes", prev=r)
    people = _people(db)
    assert list(people) == ["Al Ameer"] and "Alamir" in people["Al Ameer"].aliases
    assert _title(db) == "Lunch with Al Ameer"
    assert db.scalar(select(func.count()).select_from(m.RecordPerson)) == 1
    r3 = _say(o, "undo", prev=r2)
    assert set(_people(db)) == {"Al Ameer", "Alamir"} and _title(db) == "Lunch with Alamir"
    assert _people(db)["Al Ameer"].aliases == []
    assert db.scalar(select(func.count()).select_from(m.RecordPerson)) == 1


@requires_db
def test_merge_declined_changes_nothing(world):
    o, be, db = world
    db.add(m.Person(canonical_name="Al Ameer", aliases=[]))
    db.flush()
    _meet(o, be)
    r = _say(o, "it's spelled Al Ameer")
    _say(o, "no", prev=r)
    assert set(_people(db)) == {"Al Ameer", "Alamir"}


@requires_db
def test_spelling_equal_to_a_name_just_used_is_a_no_op(world):
    o, be, db = world
    _dinner(o, be)
    r = _say(o, "it's spelled Areeba")
    # "Areeba" is already the person; only the place could be renamed, and it merges/asks
    assert list(_people(db)) == ["Areeba"]
    assert "Areeba" not in _places(db)


@requires_db
def test_forget_by_words(world):
    o, be, db = world
    _meet(o, be)
    _say(o, "it's spelled Al Ameer")
    r = _say(o, 'forget that "Alamir" means Al Ameer')
    assert "Forgotten" in r.message and _people(db)["Al Ameer"].aliases == []


@requires_db
def test_no_target_and_a_bare_name_is_a_normal_turn(world):
    o, be, db = world
    be.set_extraction(ExtractionResult())
    res = _say(o, "no, it's Mary")
    assert "Changed" not in res.message and not db.scalars(select(m.Person)).all()


@requires_db
def test_its_friday_is_not_a_name(world):
    o, be, db = world
    _meet(o, be)
    _say(o, "no it's Friday")
    assert "Friday" not in _people(db) and "Alamir" in _people(db)


@requires_db
def test_inline_parenthetical_stores_the_corrected_name_and_remembers(world):
    o, be, db = world
    be.set_extraction(ExtractionResult(
        people=[ExtractedPerson(name="Areeba", confidence=.9)],
        places=[ExtractedPlace(name="Al Ameer", confidence=.9)],
        records=[ExtractedRecord(kind="event", title="Dinner at Al Ameer with Areeba",
                                 people=["Areeba"], places=["Al Ameer"], confidence=.9)]))
    res = _say(o, "Im having dinner at a neice (al ameer) with areeba")
    assert "dinner at Al Ameer with areeba" in db.scalars(select(m.Utterance)).all()[-1].text
    assert _places(db)["Al Ameer"].aliases == ["a neice"]
    assert 'remember "a neice" means Al Ameer' in res.message


@requires_db
def test_inline_appositive(world):
    o, be, db = world
    be.set_extraction(ExtractionResult(places=[ExtractedPlace(name="Al Ameer", confidence=.9)],
                                       records=[ExtractedRecord(kind="event", title="Dinner", places=["Al Ameer"],
                                                                confidence=.9)]))
    _say(o, "dinner at a neice, that's Al Ameer, tonight")
    assert db.scalars(select(m.Utterance)).all()[-1].text.startswith("dinner at Al Ameer, tonight")
    assert _places(db)["Al Ameer"].aliases == ["a neice"]


@requires_db
def test_two_names_in_parentheses_are_not_a_correction(world):
    o, be, db = world
    from io_assistant.namefix import inline_corrections
    assert inline_corrections("call Dan (Sam) tomorrow")[1] == []
    assert inline_corrections("call mum (my mother) tomorrow")[1] == []
    assert inline_corrections("lunch at noon (tomorrow)")[1] == []


# ------------------------------------------------------------- voice repair
def _known(db, *names):
    for n in names:
        db.add(m.Person(canonical_name=n, aliases=[]))
    db.flush()


@requires_db
def test_voice_confident_repair_is_silent(world):
    o, be, db = world
    _known(db, "Oleksandr Kovalenko")
    be.set_extraction(ExtractionResult(records=[ExtractedRecord(kind="note", title="x", confidence=.9)]))
    _say(o, "Call aleksandr kovalenko tomorrow", source="voice")
    assert db.scalars(select(m.Utterance)).all()[-1].text == "Call Oleksandr Kovalenko tomorrow"


@requires_db
def test_voice_unsure_asks_then_remembers(world):
    o, be, db = world
    _known(db, "Mehnaz")
    be.set_extraction(ExtractionResult(records=[ExtractedRecord(kind="note", title="x", confidence=.9)]))
    r = _say(o, "Call mainaz tomorrow", source="voice")
    assert r.message == "Did you mean Mehnaz?" and r.ask is not None
    assert not [x for x in db.scalars(select(m.Record))]          # garbage was not stored
    r2 = _say(o, "yes", prev=r, source="voice")
    assert db.scalars(select(m.Utterance)).all()[-1].text == "Call Mehnaz tomorrow"
    assert _people(db)["Mehnaz"].aliases == ["mainaz"]
    # next time it is silent
    r3 = _say(o, "Call mainaz again", source="voice")
    assert r3.ask is None or r3.ask.handler != "name_fix"


@requires_db
def test_voice_unsure_no_keeps_original(world):
    o, be, db = world
    _known(db, "Mehnaz")
    be.set_extraction(ExtractionResult(records=[ExtractedRecord(kind="note", title="x", confidence=.9)]))
    r = _say(o, "Call mainaz tomorrow", source="voice")
    _say(o, "no", prev=r, source="voice")
    assert db.scalars(select(m.Utterance)).all()[-1].text == "Call mainaz tomorrow"
    assert _people(db)["Mehnaz"].aliases == []


@requires_db
def test_voice_ask_answered_by_spelling(world):
    o, be, db = world
    _known(db, "Mehnaz")
    be.set_extraction(ExtractionResult(records=[ExtractedRecord(kind="note", title="x", confidence=.9)]))
    r = _say(o, "Call mainaz tomorrow", source="voice")
    _say(o, "M-E-H-N-A-Z", prev=r, source="voice")
    assert db.scalars(select(m.Utterance)).all()[-1].text == "Call Mehnaz tomorrow"


@requires_db
def test_typed_text_is_never_repaired(world):
    o, be, db = world
    _known(db, "Mehnaz")
    be.set_extraction(ExtractionResult(records=[ExtractedRecord(kind="note", title="x", confidence=.9)]))
    r = _say(o, "Call mainaz tomorrow")
    assert r.ask is None or r.ask.handler != "name_fix"


@requires_db
def test_common_word_is_not_replaced(world):
    o, be, db = world
    _known(db, "Neis")                       # a known name that sounds like "niece"
    be.set_extraction(ExtractionResult(records=[ExtractedRecord(kind="note", title="x", confidence=.9)]))
    r = _say(o, "my niece is visiting on friday", source="voice")
    assert r.ask is None or r.ask.handler != "name_fix"
    assert db.scalars(select(m.Utterance)).all()[-1].text == "my niece is visiting on friday"
