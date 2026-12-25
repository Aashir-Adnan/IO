"""Recall retrieval repairs (golden group 2): the small planner often picks a
wrong target / kind / domain or an entity IO has no row for. The pipeline must
still find the seeded facts, deterministically (query/repair.py)."""
import datetime as dt
import hashlib
import re

from tests.conftest import requires_db
from io_assistant.collections.registry import upsert_collection
from io_assistant.db import models as m
from io_assistant.models_domain import ExtractedCollection
from io_assistant.query.pipeline import QueryPipeline
from io_assistant.query.respond import rows_to_json

NOW = dt.datetime(2026, 12, 24, 10, 0, tzinfo=dt.timezone.utc)


class BagEmbedder:
    """Hashed bag of words: texts sharing words are close, others orthogonal."""
    def embed_one(self, t):
        v = [0.0] * 768
        for w in re.findall(r"[a-z0-9]+", t.lower()):
            if len(w) > 2:
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 768] += 1.0
        n = sum(x * x for x in v) ** 0.5 or 1.0
        return [x / n for x in v]

    def embed(self, ts):
        return [self.embed_one(t) for t in ts]


EMB = BagEmbedder()


def _rec(db, title, **kw):
    u = m.Utterance(text=title, source="text", captured_at=NOW)
    db.add(u); db.flush()
    r = m.Record(kind=kw.pop("kind", "fact"), domain=kw.pop("domain", "home"), title=title,
                 attributes={}, source_utterance_id=u.id, embedding=EMB.embed_one(title), **kw)
    db.add(r); db.flush()
    return r


def _ask(db, config, fake_backend, question, plan):
    fake_backend.set_plan({"subqueries": [plan], "answer_shape": "text"})
    fake_backend.set_answer("ok")
    ans = QueryPipeline(fake_backend, EMB, config.resolver).answer(db, question, NOW)
    return ans, [r["title"] for r in fake_backend.last_phrase_rows] if ans.n_rows else []


@requires_db
def test_named_list_beats_a_made_up_kind(db, config, fake_backend):
    for t in ("Piranesi", "Dune"):
        r = _rec(db, t, kind="to_read", domain="leisure", status="open")
        upsert_collection(db, kind_slug="to_read", example_record_id=r.id, now=NOW,
                          proposal=ExtractedCollection(name="Books to read", item_noun="book",
                                                       checkable=True))
    _rec(db, "Passport is in the top drawer of my desk")
    _, titles = _ask(db, config, fake_backend, "What books do I have to read?",
                     {"target_type": "record", "kind_filter": ["book"],
                      "domain_filter": ["learning"], "entities": ["books"],
                      "status_filter": ["open"], "semantic_hint": "books to read"})
    assert sorted(titles) == ["Dune", "Piranesi"]


@requires_db
def test_wrong_domain_is_relaxed_when_nothing_matches(db, config, fake_backend):
    _rec(db, "Pay electricity bill", kind="task", domain="finance", status="done")
    _rec(db, "Call the plumber", kind="task", domain="home", status="open")
    _, titles = _ask(db, config, fake_backend, "Which tasks have I finished?",
                     {"target_type": "record", "kind_filter": ["task"],
                      "domain_filter": ["job"], "status_filter": ["done"]})
    assert titles == ["Pay electricity bill"]


@requires_db
def test_a_day_question_finds_any_kind_dated_that_day(db, config, fake_backend):
    _rec(db, "Buy a birthday gift for Mom", kind="task", domain="family", status="open",
         due_at=dt.datetime(2026, 12, 30, 0, 0, tzinfo=dt.timezone.utc))
    _, titles = _ask(db, config, fake_backend, "What have I got on the books for the 30th?",
                     {"target_type": "record", "kind_filter": ["event"],
                      "domain_filter": ["social"], "entities": ["30th"],
                      "time_window": {"start": "2026-12-30T00:00:00+00:00",
                                      "end": "2026-12-30T23:59:59+00:00"}})
    assert titles == ["Buy a birthday gift for Mom"]


@requires_db
def test_unknown_place_target_falls_back_to_the_records(db, config, fake_backend):
    _rec(db, "I parked the car on level 3 of the Westland garage")
    _rec(db, "The wifi password is written in the blue notebook")
    db.add(m.Place(name="Westland Library", aliases=[])); db.flush()
    _, titles = _ask(db, config, fake_backend, "Where did I park the car?",
                     {"target_type": "place", "domain_filter": ["home"], "entities": ["the car"],
                      "semantic_hint": "parked car garage", "aggregation": "latest"})
    assert titles == ["I parked the car on level 3 of the Westland garage"]


@requires_db
def test_a_role_in_a_persons_notes_resolves_the_person(db, config, fake_backend):
    db.add_all([m.Person(canonical_name="Priya Nair", aliases=[], notes="my dentist"),
                m.Person(canonical_name="Sara Khan", aliases=["mom"], notes="my mom")])
    db.flush()
    _, titles = _ask(db, config, fake_backend, "What's my dentist's name?",
                     {"target_type": "person", "entities": ["dentist"],
                      "semantic_hint": "dentist's name", "aggregation": "list"})
    assert titles == ["Priya Nair"]


@requires_db
def test_count_questions_are_not_relaxed(db, config, fake_backend):
    _rec(db, "Pay electricity bill", kind="task", domain="finance", status="done")
    fake_backend.set_plan({"subqueries": [{"target_type": "record", "kind_filter": ["book"],
                                           "aggregation": "count"}], "answer_shape": "text"})
    fake_backend.set_answer("none")
    ans = QueryPipeline(fake_backend, EMB, config.resolver).answer(
        db, "how many books do I have?", NOW)
    assert ans.count == 0


def test_a_dateless_fact_has_no_when():
    """created_at is when it was written down, not when the fact happens: the
    model read it as the date ("Dan's birthday is December 24")."""
    import types
    obj = types.SimpleNamespace(title="Dan's birthday is March 3", kind="fact", status=None,
                                occurred_at=None, due_at=None, date=None, body=None,
                                created_at=NOW, attributes={})
    d = rows_to_json([types.SimpleNamespace(obj=obj, target_type="record")], NOW)[0]
    assert d["when"] is None


@requires_db
def test_status_filter_also_bounds_the_semantic_hits(db, config, fake_backend):
    _rec(db, "Pay electricity bill", kind="task", domain="finance", status="done")
    _rec(db, "Call the plumber about the finished tasks", kind="task", domain="home", status="open")
    _, titles = _ask(db, config, fake_backend, "Which tasks have I finished?",
                     {"target_type": "record", "kind_filter": ["task"], "domain_filter": ["job"],
                      "status_filter": ["done"], "semantic_hint": "finished tasks"})
    assert titles == ["Pay electricity bill"]
