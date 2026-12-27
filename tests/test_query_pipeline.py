import datetime as dt

from tests.conftest import requires_db
from io_assistant.db import models as m
from io_assistant.query.pipeline import QueryPipeline

NOW = dt.datetime(2026, 9, 8, 12, 0, tzinfo=dt.timezone.utc)


class _Emb:
    def embed_one(self, t):
        return [0.0] * 768

    def embed(self, ts):
        return [[0.0] * 768 for _ in ts]


@requires_db
def test_pipeline_answers_from_stored_record(db, config, fake_backend):
    u = m.Utterance(text="dinner with Nafay", source="text", captured_at=NOW)
    db.add(u)
    db.flush()
    p = m.Person(canonical_name="Nafay", aliases=[])
    db.add(p)
    db.flush()
    r = m.Record(kind="event", domain="social", title="dinner with Nafay",
                 occurred_at=NOW - dt.timedelta(days=2), attributes={},
                 source_utterance_id=u.id)
    db.add(r)
    db.flush()
    db.add(m.RecordPerson(record_id=r.id, person_id=p.id))
    db.flush()

    fake_backend.set_plan({
        "subqueries": [{"target_type": "record", "kind_filter": ["event"],
                        "entities": ["Nafay"],
                        "time_window": {"start": "last week", "end": "today"}}],
        "answer_shape": "text",
    })
    fake_backend.set_answer("You had dinner with Nafay two days ago.")

    pipe = QueryPipeline(fake_backend, _Emb(), config.resolver)
    ans = pipe.answer(db, "when did I last see Nafay?", NOW)
    assert ans.n_rows == 1
    assert "Nafay" in ans.text


@requires_db
def test_family_query_passes_names_and_body_to_phrasing(db, config, fake_backend):
    """Regression: "who is my family" returned a person-target plan whose rows
    reached the phrasing model with title=null (Person uses canonical_name) and
    no body — so the model refused. The row JSON must carry both now."""
    u = m.Utterance(text="my family", source="text", captured_at=NOW)
    db.add(u); db.flush()
    people = []
    for name in ("Mehnaz Afzal", "Adnan Afzal", "Zoha Adnan"):
        p = m.Person(canonical_name=name, aliases=[])
        db.add(p); db.flush()
        people.append(p)
    r = m.Record(
        kind="fact", domain="social", title="Family relationships",
        body="Mother is Mehnaz Afzal, father is Adnan Afzal (physiotherapist), "
             "sister is Zoha Adnan",
        attributes={}, source_utterance_id=u.id,
    )
    db.add(r); db.flush()
    for p in people:
        db.add(m.RecordPerson(record_id=r.id, person_id=p.id))
    db.flush()

    fake_backend.set_plan({
        "subqueries": [{"target_type": "record", "domain_filter": ["social"],
                        "semantic_hint": "family relationships"}],
        "answer_shape": "text",
    })
    fake_backend.set_answer("Your mother is Mehnaz Afzal, your father Adnan Afzal, "
                            "your sister Zoha Adnan.")

    pipe = QueryPipeline(fake_backend, _Emb(), config.resolver)
    ans = pipe.answer(db, "who is my family?", NOW)

    blob = str(fake_backend.last_phrase_rows)
    assert "Mehnaz Afzal" in blob and "physiotherapist" in blob
    assert "Zoha Adnan" in ans.text


@requires_db
def test_person_target_rows_carry_the_name(db, config, fake_backend):
    u = m.Utterance(text="x", source="text", captured_at=NOW)
    db.add(u); db.flush()
    db.add(m.Person(canonical_name="Priya", aliases=[], notes="ceramics friend"))
    db.flush()

    fake_backend.set_plan({"subqueries": [{"target_type": "person"}],
                           "answer_shape": "text"})
    fake_backend.set_answer("Priya.")
    QueryPipeline(fake_backend, _Emb(), config.resolver).answer(db, "who is Priya?", NOW)

    row = next(x for x in fake_backend.last_phrase_rows if x["type"] == "person")
    assert row["title"] == "Priya"
    assert row["notes"] == "ceramics friend"


@requires_db
def test_planner_sees_known_lists_and_seen_kinds_in_context(db, fake_backend, config, stub_embedder):
    u = m.Utterance(text="x", source="text", captured_at=NOW); db.add(u); db.flush()
    db.add(m.Collection(kind_slug="watchlist", name="watchlist",
                        synonyms=["watchlist", "movies to watch"], field_hint={}))
    for i in range(3):
        db.add(m.Record(kind="giftlist", title=f"gift {i}", source_utterance_id=u.id))
    db.flush()
    # kind_filter matches nothing, so retrieval comes back empty and the
    # Responder short-circuits without calling backend.phrase() — otherwise
    # that later call would overwrite FakeBackend.last_context with the
    # plain (unchanged) `context` it receives, masking the planner's context.
    fake_backend.set_plan({"subqueries": [{"target_type": "record",
                                           "kind_filter": ["nonexistent"]}],
                           "answer_shape": "text"})
    QueryPipeline(fake_backend, stub_embedder, config.resolver).answer(
        db, "what's on my watchlist", NOW, context="prior turn")
    ctx = fake_backend.last_context or ""
    assert "Known lists" in ctx and "watchlist" in ctx
    assert "Seen kinds" in ctx and "giftlist" in ctx


@requires_db
def test_count_aggregation_reports_a_number(db, fake_backend, config, stub_embedder):
    u = m.Utterance(text="x", source="text", captured_at=NOW); db.add(u); db.flush()
    for i in range(4):
        db.add(m.Record(kind="watchlist", title=f"film {i}", status="open",
                        source_utterance_id=u.id))
    db.flush()
    fake_backend.set_plan({"subqueries": [
        {"target_type": "record", "kind_filter": ["watchlist"], "aggregation": "count"}],
        "answer_shape": "text"})
    fake_backend.set_answer("You have 4.")
    ans = QueryPipeline(fake_backend, stub_embedder, config.resolver).answer(
        db, "how many films on my list", NOW)
    assert ans.count == 4
    # The count path must still go through a real phrase() call (routed
    # through Responder.run(force=True)), not silently return the fallback
    # "I don't have anything" text that a pure-count (rows-empty) query would
    # otherwise trigger.
    assert ans.text == "You have 4."
    assert "phrase" in fake_backend.calls
    assert fake_backend.last_phrase_rows == []


@requires_db
def test_count_survives_a_large_fresh_list_in_a_combined_query(db, fake_backend, config, stub_embedder):
    """Regression: a count subquery's synthetic row used to be ranked
    alongside real rows (it has no date, so it scored like a very old row)
    and could be evicted from the top-N by a large fresher list subquery,
    silently dropping the count."""
    u = m.Utterance(text="x", source="text", captured_at=NOW); db.add(u); db.flush()
    for i in range(4):
        db.add(m.Record(kind="watchlist", title=f"film {i}", status="open",
                        source_utterance_id=u.id))
    for i in range(25):
        db.add(m.Record(kind="event", title=f"event {i}",
                        occurred_at=NOW - dt.timedelta(hours=i),
                        source_utterance_id=u.id))
    db.flush()
    fake_backend.set_plan({"subqueries": [
        {"target_type": "record", "kind_filter": ["watchlist"], "aggregation": "count"},
        {"target_type": "record", "kind_filter": ["event"]},
    ], "answer_shape": "text"})
    fake_backend.set_answer("4 films; here's what happened.")
    ans = QueryPipeline(fake_backend, stub_embedder, config.resolver).answer(
        db, "how many films, and what happened recently?", NOW)
    assert ans.count == 4


# ── recall by confidence, not by count ───────────────────────────────────────
import math  # noqa: E402

from io_assistant.config import QueryConfig  # noqa: E402


def _vec(sim):
    """A unit vector whose cosine similarity to the query vector e0 is `sim`."""
    return [sim, math.sqrt(1 - sim * sim)] + [0.0] * 766


class _QEmb(_Emb):
    def embed_one(self, t):
        return [1.0] + [0.0] * 767


def _seed_movies(db, n_rel=60, n_unrel=40, *, with_open_task=False):
    u = m.Utterance(text="s", source="text", captured_at=NOW)
    db.add(u); db.flush()
    rel = []
    for i in range(n_rel):
        r = m.Record(kind="note", domain="media", title=f"watched movie {i}",
                     occurred_at=NOW - dt.timedelta(days=400 + i), attributes={},
                     source_utterance_id=u.id, embedding=_vec(0.5 + i * 0.004))
        db.add(r); rel.append(r)
    for i in range(n_unrel):
        db.add(m.Record(kind="note", domain="money", title=f"paid bill {i}",
                        occurred_at=NOW - dt.timedelta(days=1), attributes={},
                        source_utterance_id=u.id, embedding=_vec(0.3 + i * 0.001)))
    db.flush()
    return rel


def _plan(fake_backend, **sq):
    fake_backend.set_plan({"subqueries": [{"target_type": "record",
                                           "semantic_hint": "movies", **sq}],
                           "answer_shape": "text"})
    fake_backend.set_answer("ok")


@requires_db
def test_recall_keeps_all_relevant_rows_and_drops_unrelated(db, config, fake_backend):
    rel = _seed_movies(db)
    _plan(fake_backend)
    ans = QueryPipeline(fake_backend, _QEmb(), config.resolver).answer(
        db, "which movies did I watch?", NOW)
    assert {r.record_id for r in ans.list_records} == {r.id for r in rel}
    assert ans.n_rows == ans.total_rows == 60
    assert len(fake_backend.last_phrase_rows) == 60
    assert "Showing" not in ans.text


@requires_db
def test_safety_ceiling_bounds_prompt_and_says_so(db, config, fake_backend):
    _seed_movies(db)
    _plan(fake_backend)
    fake_backend.set_answer("You watched several movies.")   # an answer that uses the rows
    pipe = QueryPipeline(fake_backend, _QEmb(), config.resolver,
                         query_cfg=QueryConfig(), num_ctx=1500)   # ~2.2k chars of rows
    ans = pipe.answer(db, "which movies did I watch?", NOW)
    shown = len(fake_backend.last_phrase_rows)
    assert 0 < shown < 60
    assert ans.n_rows == shown and ans.total_rows == 60
    assert len(ans.list_records) == 60                    # the full set stays available
    assert f"Showing {shown} of 60" in ans.text


@requires_db
def test_counting_question_uses_the_full_set_not_the_truncated_list(db, config, fake_backend):
    _seed_movies(db)
    _plan(fake_backend)
    seen = {}
    orig = fake_backend.phrase
    fake_backend.phrase = lambda q, rows, shape, **k: (seen.update(q=q), orig(q, rows, shape, **k))[1]
    pipe = QueryPipeline(fake_backend, _QEmb(), config.resolver,
                         query_cfg=QueryConfig(), num_ctx=1500)
    ans = pipe.answer(db, "how many movies did I watch?", NOW)
    assert ans.count == 60
    assert "there are 60 matching items" in seen["q"]
    assert len(fake_backend.last_phrase_rows) < 60


@requires_db
def test_broad_kind_filter_does_not_make_unrelated_rows_exact_matches(db, config, fake_backend):
    rel = _seed_movies(db)
    _plan(fake_backend, kind_filter=["note"])      # every seeded row is a note
    ans = QueryPipeline(fake_backend, _QEmb(), config.resolver).answer(
        db, "which movies did I watch?", NOW)
    assert {r.record_id for r in ans.list_records} == {r.id for r in rel}


@requires_db
def test_exact_structured_and_overdue_rows_survive_with_no_similarity(db, config, fake_backend):
    _seed_movies(db, n_rel=5, n_unrel=0)
    u = db.query(m.Utterance).first()
    od = m.Record(kind="task", title="renew passport", status="open", attributes={},
                  due_at=NOW - dt.timedelta(days=3), source_utterance_id=u.id,
                  embedding=_vec(0.1))
    db.add(od); db.flush()
    _plan(fake_backend, kind_filter=["task"], status_filter=["open"])
    ans = QueryPipeline(fake_backend, _QEmb(), config.resolver).answer(db, "what's open?", NOW)
    assert od.id in {r.record_id for r in ans.list_records}
