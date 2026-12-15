from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import func, select

from io_assistant.backend.interface import BackendParseError
from io_assistant.db import models as m
from io_assistant.importer.parsers import Conversation, Export, Turn
from io_assistant.importer.staging import (
    BackendUnavailable, commit_job, create_job, next_pending_batch, preview,
    run_batch, undo_job,
)
from io_assistant.models_domain import (
    ExtractedItem, ExtractedOccasion, ExtractedPerson, ExtractedPlace, ExtractedRecord,
    ExtractionResult,
)
from io_assistant.persist.writer import persist_store
from io_assistant.resolve.resolver import EntityResolver
from tests.conftest import StubEmbedder, requires_db

T = dt.datetime(2024, 3, 1, 10, 0, tzinfo=dt.timezone.utc)
GATE = 0.6


class ScriptBackend:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def label_names(self, names, text):
        self.calls.append(("label", tuple(names)))
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return {n: r.get(n, "other") for n in names}

    def extract(self, text, now, *, context=None):
        self.calls.append((text, now))
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _export(*texts):
    turns = [Turn(t, T + dt.timedelta(days=i)) for i, t in enumerate(texts)]
    return Export("chatgpt", [Conversation("c", "t", turns)], len(texts), len(texts))


def _family() -> ExtractionResult:
    return ExtractionResult(
        people=[ExtractedPerson(name="Sara", aliases=["wife"], confidence=0.9),
                ExtractedPerson(name="Ali", confidence=0.9)],
        places=[ExtractedPlace(name="Lahore", confidence=0.9)],
        occasions=[ExtractedOccasion(name="Ali's birthday", date_phrase="March 3", confidence=0.8)],
        records=[
            ExtractedRecord(kind="note", domain="social", title="moved to Lahore with wife Sara",
                            people=["Sara"], places=["Lahore"], confidence=0.9),
            ExtractedRecord(kind="note", domain="social", title="brother Ali",
                            people=["Ali"], occasions=["Ali's birthday"], confidence=0.9),
            ExtractedRecord(kind="health_note", domain="health", title="allergic to peanuts",
                            confidence=0.9),
            ExtractedRecord(kind="task", domain="errand", title="buy a gift for Ali",
                            due_phrase="tomorrow", people=["Ali"], confidence=0.9),
        ])


def _job(db, backend=None):
    job = create_job(db, _export(
        "My wife Sara and I moved to Lahore.",
        "My brother Ali's birthday is March 3, I need to buy him a gift tomorrow.",
        "I'm allergic to peanuts.",
    ), "conversations.json")
    backend = backend or ScriptBackend([_family()])
    while (b := next_pending_batch(db, job.id)) is not None:
        run_batch(db, backend, job, b)
    return job, backend


def _resolver(db, config):
    return EntityResolver(db, StubEmbedder(), config.resolver)


@requires_db
def test_create_job_stages_batches(db):
    job = create_job(db, _export("My wife Sara and I moved to Lahore.", "What is 2+2?"), "x.zip")
    assert job.status == "running" and job.total_batches == 1
    assert job.stats["kept"] == 1 and job.stats["user_messages"] == 2
    b = next_pending_batch(db, job.id)
    assert b.lines[0]["text"] == "My wife Sara and I moved to Lahore."


@requires_db
def test_nothing_personal_is_ready_with_no_calls(db):
    job = create_job(db, _export("What is 2+2?"), "x.zip")
    assert job.status == "ready" and job.total_batches == 0


@requires_db
def test_run_batch_one_call_per_batch(db):
    job, backend = _job(db)
    assert len(backend.calls) == 1
    text, now = backend.calls[0]
    assert text.startswith("- My wife Sara") and now == T + dt.timedelta(days=2)
    assert job.status == "ready" and job.model_calls == 1 and job.done_batches == 1


@requires_db
def test_parse_error_retries_once_then_marks_failed(db):
    job, backend = _job(db, ScriptBackend([BackendParseError("x"), BackendParseError("y")]))
    assert job.model_calls == 2 and job.status == "ready"
    assert db.execute(select(m.ImportBatch.status)).scalars().all()[-1] == "failed"


@requires_db
def test_backend_down_leaves_batch_pending(db):
    job = create_job(db, _export("I live in Lahore."), "x")
    b = next_pending_batch(db, job.id)
    with pytest.raises(BackendUnavailable):
        run_batch(db, ScriptBackend([ConnectionError("ollama down")]), job, b)
    assert next_pending_batch(db, job.id).id == b.id      # resumable


@requires_db
def test_preview_flags_and_matches(db, config):
    # Ali is already known
    persist_store(db, StubEmbedder(), _resolver(db, config), utterance_text="Ali",
                  source="text", captured_at=T, now=T, confidence_gate=GATE,
                  extraction=ExtractionResult(people=[ExtractedPerson(name="Ali", confidence=1)]))
    job, _ = _job(db)
    p = preview(db, job, _resolver(db, config), confidence_gate=GATE)
    s = p["summary"]
    assert s["people"] == 2 and s["people_match"] == 1
    assert s["places"] == 1 and s["facts"] == 4 and s["sensitive"] == 1
    facts = {f["title"]: f for f in p["groups"]["facts"]}
    assert facts["allergic to peanuts"]["checked"] is False
    assert facts["allergic to peanuts"]["reason"] == "health or money"
    assert facts["buy a gift for Ali"]["reason"] == "old to-do"
    assert facts["moved to Lahore with wife Sara"]["checked"] is True
    assert facts["moved to Lahore with wife Sara"]["source"] == "My wife Sara and I moved to Lahore."
    ali = next(x for x in p["groups"]["people"] if x["name"] == "Ali")
    assert ali["status"] == "match" and ali["match"] == "Ali"


@requires_db
def test_commit_defaults_tags_provenance_and_grounds_dates(db, config):
    job, _ = _job(db)
    counts = commit_job(db, job, StubEmbedder(), _resolver(db, config), confidence_gate=GATE)
    assert counts["records"] == 2              # health + old to-do left out
    assert counts["people"] == 2 and counts["places"] == 1 and counts["occasions"] == 1
    assert job.status == "committed"
    utt = db.execute(select(m.Utterance).where(m.Utterance.source == "import:chatgpt")).scalar_one()
    assert utt.captured_at == T + dt.timedelta(days=2)
    tables = dict(db.execute(select(m.ImportRow.table_name, func.count())
                             .where(m.ImportRow.job_id == job.id)
                             .group_by(m.ImportRow.table_name)).all())
    assert tables == {"utterances": 1, "records": 2, "people": 2, "places": 1, "occasions": 1}
    occ = db.execute(select(m.Occasion).where(m.Occasion.name == "Ali's birthday")).scalar_one()
    # "March 3" grounded against the line's 2024 time, not today
    assert occ.date == dt.date(2024, 3, 3)


@requires_db
def test_commit_respects_exclusions_and_sensitive_toggle(db, config):
    job, _ = _job(db)
    commit_job(db, job, StubEmbedder(), _resolver(db, config), confidence_gate=GATE,
               excluded=["person:sara", "r0.0"], include_sensitive=True,
               picked=["r0.0", "r0.1", "r0.2", "r0.3"])
    titles = set(db.execute(select(m.Record.title)).scalars())
    assert "allergic to peanuts" in titles and "buy a gift for Ali" in titles
    assert "moved to Lahore with wife Sara" not in titles
    assert db.execute(select(m.Person).where(m.Person.canonical_name == "Sara")).first() is None
    task = db.execute(select(m.Record).where(m.Record.title == "buy a gift for Ali")).scalar_one()
    # "tomorrow" said on day 1 (2024-03-02) -> 2024-03-03
    assert task.due_at.date() == dt.date(2024, 3, 3)


@requires_db
def test_undo_removes_everything_it_added(db, config):
    before = {t: db.execute(select(func.count()).select_from(t)).scalar()
              for t in (m.Record, m.Person, m.Place, m.Occasion, m.Utterance)}
    job, _ = _job(db)
    commit_job(db, job, StubEmbedder(), _resolver(db, config), confidence_gate=GATE)
    out = undo_job(db, job)
    assert out["removed"]["records"] == 2 and out["kept"] == 0
    after = {t: db.execute(select(func.count()).select_from(t)).scalar() for t in before}
    assert after == before
    assert job.status == "undone"
    # deletes went through the ORM, so sync has tombstones for them
    assert db.execute(select(func.count()).select_from(m.SyncTombstone)).scalar() >= 5


@requires_db
def test_undo_keeps_entities_used_elsewhere(db, config):
    job, _ = _job(db)
    commit_job(db, job, StubEmbedder(), _resolver(db, config), confidence_gate=GATE)
    # a later chat mentions Sara
    persist_store(db, StubEmbedder(), _resolver(db, config), utterance_text="Sara called",
                  source="text", captured_at=T, now=T, confidence_gate=GATE,
                  extraction=ExtractionResult(records=[ExtractedRecord(
                      kind="event", title="Sara called", people=["Sara"], confidence=0.9)]))
    out = undo_job(db, job)
    assert out["kept"] == 1
    assert db.execute(select(m.Person).where(m.Person.canonical_name == "Sara")).first() is not None
    assert db.execute(select(m.Record).where(m.Record.title == "Sara called")).first() is not None


@requires_db
def test_commit_twice_or_undo_uncommitted_refused(db, config):
    job, _ = _job(db)
    with pytest.raises(ValueError):
        undo_job(db, job)
    commit_job(db, job, StubEmbedder(), _resolver(db, config), confidence_gate=GATE)
    with pytest.raises(ValueError):
        commit_job(db, job, StubEmbedder(), _resolver(db, config), confidence_gate=GATE)


def test_grounding_drops_what_the_sentences_never_said():
    from io_assistant.importer.staging import ground_to_lines
    lines = [{"text": "My dog Rex is a labrador.", "at": None},
             {"text": "My brother Ali's birthday is March 3.", "at": None}]
    ext = {
        "people": [{"name": "Ali", "aliases": [], "confidence": 0.9},
                   {"name": "me", "aliases": [], "confidence": 0.9},
                   {"name": "Zed", "aliases": [], "confidence": 0.9}],
        "places": [], "occasions": [{"name": "Ali's birthday", "date_phrase": "March 3", "confidence": 0.8}],
        "items": [{"name": "trash", "aliases": [], "confidence": 0.7},
                  {"name": "dog", "aliases": [], "confidence": 0.7}],
        "records": [
            {"kind": "chore", "title": "take out trash", "items": ["trash"], "confidence": 0.9},
            {"kind": "note", "title": "Rex the labrador", "items": ["dog"],
             "people": ["me", "Zed"], "confidence": 0.9},
        ],
    }
    out = ground_to_lines(ext, lines)
    assert [p["name"] for p in out["people"]] == ["Ali"]
    assert [i["name"] for i in out["items"]] == ["dog"]
    assert [r["title"] for r in out["records"]] == ["Rex the labrador"]
    assert out["records"][0]["people"] == []
    assert out["occasions"][0]["name"] == "Ali's birthday"


def test_fitness_is_not_sensitive_but_medical_is():
    from io_assistant.importer.staging import is_sensitive
    assert not is_sensitive({"domain": "health", "kind": "gym_session", "title": "cricket practice"})
    assert is_sensitive({"domain": "health", "kind": "health_note", "title": "peanut allergy"})
    assert is_sensitive({"domain": "finance", "kind": "note", "title": "paid for lunch"})
    assert is_sensitive({"domain": "job", "kind": "note", "title": "salary is 90k"})


def test_paste_sections_carry_to_batch_lines(db):
    from io_assistant.importer.parsers import parse_text
    job = create_job(db, parse_text("# Work history\nI joined Acme in June 2024.\n# People\nMy sister is Sara."), "p")
    b = next_pending_batch(db, job.id)
    assert [(ln["text"], ln["section"]) for ln in b.lines] == [
        ("I joined Acme in June 2024.", "Work history"), ("My sister is Sara.", "People")]


def test_verbatim_facts_from_paste():
    from io_assistant.importer.staging import verbatim_facts
    lines = [
        {"text": "My name is Aashir Adnan.", "at": None, "section": "Identity and contact"},
        {"text": "I joined Granjur Technologies in Lahore as a backend intern.", "at": None, "section": "Work history"},
        {"text": "I had an interview with ML Stack Solutions.", "at": None, "section": "Job search"},
        {"text": "My laptop is an ASUS TUF Dash F15.", "at": None, "section": "Hardware and setup"},
        {"text": "I made address labels for Mehnaz Afzal.", "at": None, "section": "People"},
        {"text": "My sister Sara's birthday is 3 March.", "at": None, "section": "People"},
    ]
    ext = {
        "people": [{"name": n, "aliases": [], "confidence": 0.9} for n in
                   ("Aashir Adnan", "ML Stack Solutions", "Mehnaz Afzal", "Sara")],
        "places": [{"name": "Lahore", "aliases": [], "confidence": 0.9}],
        "items": [{"name": n, "aliases": [], "confidence": 0.9} for n in
                  ("ASUS TUF Dash F15", "laptop", "address labels")],
        "occasions": [{"name": "Sara's birthday", "date_phrase": "3 March", "confidence": 0.9},
                      {"name": "December 2026", "date_phrase": "December 2026", "confidence": 0.9}],
        "records": [{"kind": "task", "title": "make address labels", "confidence": 0.9}],
    }
    out = verbatim_facts(ext, lines)
    assert [p["name"] for p in out["people"]] == ["Mehnaz Afzal", "Sara"]
    assert [i["name"] for i in out["items"]] == ["ASUS TUF Dash F15"]
    assert [o["name"] for o in out["occasions"]] == ["Sara's birthday"]
    recs = out["records"]
    assert [r["title"] for r in recs] == [ln["text"] for ln in lines]
    assert {r["kind"] for r in recs} == {"fact"} and all(r["confidence"] == 1.0 for r in recs)
    assert [r["domain"] for r in recs] == ["other", "job", "job", "home", "social", "social"]
    assert recs[1]["places"] == ["Lahore"]
    assert recs[3]["items"] == ["ASUS TUF Dash F15"]
    assert recs[4]["people"] == ["Mehnaz Afzal"]
    assert recs[5]["people"] == ["Sara"] and recs[5]["occasions"] == ["Sara's birthday"]


@requires_db
def test_paste_job_commits_verbatim_facts(db, config):
    from io_assistant.importer.parsers import parse_text
    job = create_job(db, parse_text("# People\nI made address labels for Mehnaz Afzal.\n"
                                    "# Work history\nI left Granjur Technologies in September 2026."), "p")
    backend = ScriptBackend([{"Mehnaz Afzal": "person", "Granjur Technologies": "organisation"}])
    while (b := next_pending_batch(db, job.id)) is not None:
        run_batch(db, backend, job, b)
    assert backend.calls == [("label", ("Mehnaz Afzal", "Granjur Technologies"))]   # no extract call
    p = preview(db, job, _resolver(db, config), confidence_gate=GATE)
    assert [f["title"] for f in p["groups"]["facts"]] == [
        "I made address labels for Mehnaz Afzal.", "I left Granjur Technologies in September 2026."]
    assert all(f["checked"] for f in p["groups"]["facts"])
    commit_job(db, job, StubEmbedder(), _resolver(db, config), confidence_gate=GATE)
    rec = db.execute(select(m.Record).where(m.Record.title.like("I made address%"))).scalar_one()
    assert rec.kind == "fact" and rec.status is None and rec.due_at is None
    assert db.query(m.RecordPerson).filter_by(record_id=rec.id).count() == 1


@requires_db
def test_import_never_merges_lookalikes_it_created_itself(db, config):
    """Canton must not become Westland (vector lookalike) and Discord must not
    become 'Discord bot' (fuzzy subset) inside one import."""
    from io_assistant.importer.parsers import parse_text
    vec = [1.0] + [0.0] * 767
    emb = StubEmbedder({"Westland": vec, "Canton": vec})
    filler = "".join(f"I like thing number {i}.\n" for i in range(18))
    # 20 lines per batch: Westland + Discord bot land in batch 0, Canton + Discord in batch 1
    job = create_job(db, parse_text("# Home\nI live in Westland.\nI built Discord Bot.\n" + filler
                                    + "I used to live near Canton.\nI use Discord daily."), "p")
    assert job.total_batches == 2
    backend = ScriptBackend([{"Westland": "place", "Discord Bot": "thing"},
                             {"Canton": "place", "Discord": "thing"}])
    while (b := next_pending_batch(db, job.id)) is not None:
        run_batch(db, backend, job, b)
    commit_job(db, job, emb, EntityResolver(db, emb, config.resolver), confidence_gate=GATE)
    assert sorted(db.execute(select(m.Place.name)).scalars()) == ["Canton", "Westland"]
    assert sorted(db.execute(select(m.Item.name)).scalars()) == ["Discord", "Discord Bot"]


@requires_db
def test_import_still_matches_what_io_already_knew(db, config):
    from io_assistant.importer.parsers import parse_text
    persist_store(db, StubEmbedder(), _resolver(db, config), utterance_text="x", source="text",
                  captured_at=T, now=T, confidence_gate=GATE,
                  extraction=ExtractionResult(places=[ExtractedPlace(name="Westland", confidence=1)]))
    job = create_job(db, parse_text("# Home\nI live in Westland."), "p")
    backend = ScriptBackend([{"Westland": "place"}])
    while (b := next_pending_batch(db, job.id)) is not None:
        run_batch(db, backend, job, b)
    commit_job(db, job, StubEmbedder(), _resolver(db, config), confidence_gate=GATE)
    assert db.execute(select(func.count()).select_from(m.Place)).scalar() == 1


def test_verbatim_facts_drop_model_aliases():
    """'Westland' with alias 'Canton' would merge two towns: aliases are an
    identity call, and the model doesn't make those."""
    from io_assistant.importer.staging import verbatim_facts
    lines = [{"text": "I live in Westland, and used to be near Canton.", "at": None, "section": "Home"}]
    ext = {"places": [{"name": "Westland", "aliases": ["Canton"], "confidence": 0.9},
                      {"name": "Canton", "aliases": [], "confidence": 0.9}],
           "people": [{"name": "Sara", "aliases": ["Sis"], "confidence": 0.9}],
           "items": [{"name": "TUF Dash", "aliases": ["laptop"], "confidence": 0.9}]}
    out = verbatim_facts(ext, lines)
    assert all(e["aliases"] == [] for k in ("places", "people", "items") for e in out[k])
    assert out["records"][0]["places"] == ["Westland", "Canton"]


@requires_db
def test_paste_labels_decide_the_entity_type_and_drop_the_rest(db, config):
    from io_assistant.importer.parsers import parse_text
    job = create_job(db, parse_text("# People\nI made labels for Mehnaz Afzal in Canton.\n"
                                    "# Setup\nMy laptop runs Arch Linux, bought at Micro Center with Python."), "p")
    backend = ScriptBackend([{"Mehnaz Afzal": "person", "Canton": "place", "Arch Linux": "thing",
                              "Micro Center": "organisation", "Python": "other"}])
    while (b := next_pending_batch(db, job.id)) is not None:
        run_batch(db, backend, job, b)
    p = preview(db, job, _resolver(db, config), confidence_gate=GATE)
    names = {g: [x["name"] for x in p["groups"][g]] for g in ("people", "places", "items")}
    assert names == {"people": ["Mehnaz Afzal"], "places": ["Canton"], "items": ["Arch Linux"]}


@requires_db
def test_names_io_already_knows_keep_their_type_without_the_model(db, config):
    from io_assistant.importer.parsers import parse_text
    persist_store(db, StubEmbedder(), _resolver(db, config), utterance_text="x", source="text",
                  captured_at=T, now=T, confidence_gate=GATE,
                  extraction=ExtractionResult(places=[ExtractedPlace(name="Canton", confidence=1)]))
    job = create_job(db, parse_text("# Home\nI used to live near Canton with Sara."), "p")
    backend = ScriptBackend([{"Sara": "person", "Canton": "thing"}])
    while (b := next_pending_batch(db, job.id)) is not None:
        run_batch(db, backend, job, b)
    assert backend.calls == [("label", ("Sara",))]          # Canton never asked
    p = preview(db, job, _resolver(db, config), confidence_gate=GATE)
    assert [x["name"] for x in p["groups"]["places"]] == ["Canton"]


def test_own_name_spelled_as_a_handle_is_not_a_person():
    from io_assistant.importer.staging import verbatim_facts
    lines = [{"text": "My name is Aashir Adnan.", "at": None, "section": ""},
             {"text": "My GitHub username is Aashir-Adnan.", "at": None, "section": ""}]
    out = verbatim_facts({"people": [{"name": "Aashir-Adnan", "aliases": []}]}, lines)
    assert out["people"] == []
