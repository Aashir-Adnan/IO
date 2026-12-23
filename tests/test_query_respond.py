import json
import datetime as dt
import types

from io_assistant.query.respond import fit_rows, Responder, rows_to_json, section_for
from io_assistant.query.rank import RankedRow

NOW = dt.datetime(2026, 9, 10, 12, 0, tzinfo=dt.timezone.utc)


def test_empty_rows_short_circuits(fake_backend):
    out = Responder(fake_backend).run("what did I do?", [], "text")
    assert "anything" in out.lower()
    assert "phrase" not in fake_backend.calls


def test_calls_backend_with_projected_rows(fake_backend):
    fake_backend.set_answer("You had dinner with Nafay.")
    row = RankedRow(
        types.SimpleNamespace(title="dinner", kind="event", domain="social",
                              status=None, occurred_at=None, due_at=None,
                              created_at=None, name=None, date=None),
        "record", "both", 0.9,
    )
    out = Responder(fake_backend).run("dinner?", [row], "text")
    assert out == "You had dinner with Nafay."
    assert "phrase" in fake_backend.calls


def test_rows_to_json_projects_record():
    row = RankedRow(
        types.SimpleNamespace(title="pay rent", kind="task", domain="home",
                              status="open", occurred_at=None, due_at=None,
                              created_at=None, name=None, date=None),
        "record", "structured", 0.5,
    )
    d = rows_to_json([row], NOW)[0]
    assert d["type"] == "record" and d["title"] == "pay rent" and d["status"] == "open"


def test_rows_to_json_uses_person_canonical_name():
    row = RankedRow(
        types.SimpleNamespace(canonical_name="Mehnaz Afzal", notes="the user's mother",
                              title=None, name=None, occurred_at=None, due_at=None,
                              created_at=None, date=None),
        "person", "structured", 0.5,
    )
    d = rows_to_json([row], NOW)[0]
    assert d["title"] == "Mehnaz Afzal"
    assert d["notes"] == "the user's mother"


def test_rows_to_json_includes_record_body_and_attributes():
    row = RankedRow(
        types.SimpleNamespace(
            title="Family relationships", kind="fact", domain="social", status=None,
            body="Mother is Mehnaz Afzal, father is Adnan Afzal, sister is Zoha Adnan",
            attributes={"relation": "family"},
            occurred_at=None, due_at=None, created_at=None, name=None, date=None),
        "record", "structured", 0.9,
    )
    d = rows_to_json([row], NOW)[0]
    assert d["detail"].startswith("Mother is Mehnaz Afzal")
    assert d["attributes"] == {"relation": "family"}


def test_rows_to_json_marks_overdue_and_labels_due():
    row = RankedRow(
        types.SimpleNamespace(
            title="pay rent", kind="task", domain="home", status="open",
            due_at=NOW - dt.timedelta(days=2), occurred_at=None,
            created_at=None, name=None, date=None, body=None),
        "record", "structured", 0.5,
    )
    d = rows_to_json([row], NOW)[0]
    assert d["overdue"] is True
    assert d["due_label"] == "2 days ago"


def test_rows_to_json_future_due_is_not_overdue(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")     # NOW is written in UTC wall time
    row = RankedRow(
        types.SimpleNamespace(
            title="renew passport", kind="task", domain="home", status="open",
            due_at=NOW + dt.timedelta(days=1), occurred_at=None,
            created_at=None, name=None, date=None, body=None),
        "record", "structured", 0.5,
    )
    d = rows_to_json([row], NOW)[0]
    assert d["overdue"] is False
    assert d["due_label"] == "tomorrow"


def test_rows_to_json_dateless_row_has_no_due_label():
    row = RankedRow(
        types.SimpleNamespace(title="Mehnaz", canonical_name="Mehnaz",
                              status=None, due_at=None, occurred_at=None,
                              created_at=None, name=None, date=None, body=None),
        "person", "structured", 0.5,
    )
    d = rows_to_json([row], NOW)[0]
    assert d["overdue"] is False
    assert d["due_label"] is None


def test_checkable_collection_rows_are_split_open_vs_done():
    assert section_for("open") == "to_do"
    assert section_for("done") == "done"
    assert section_for(None) == "to_do"


def test_rows_to_json_adds_section_to_record_rows():
    row = RankedRow(
        types.SimpleNamespace(title="film a", kind="watchlist", domain=None,
                              status="done", occurred_at=None, due_at=None,
                              created_at=None, name=None, date=None, body=None),
        "record", "structured", 0.5,
    )
    d = rows_to_json([row], NOW)[0]
    assert d["section"] == "done"


def test_rows_to_json_omits_section_for_status_less_records():
    """Regression: a plain past event or note has status=None (nullable, no
    default) — it must not get labelled "to_do" just because `section_for`
    treats "not done" as "to_do". Only records that actually carry a status
    (tasks, checkable-collection items) get a "section" key at all."""
    row = RankedRow(
        types.SimpleNamespace(title="dinner with Nafay", kind="event", domain="social",
                              status=None, occurred_at=NOW, due_at=None,
                              created_at=None, name=None, date=None, body=None),
        "record", "structured", 0.5,
    )
    d = rows_to_json([row], NOW)[0]
    assert "section" not in d


def test_fit_rows_bounds_the_prompt_in_ranked_order():
    rows = [RankedRow(types.SimpleNamespace(title=f"movie {i} " + "x" * 100, kind="note",
                      domain="media", status=None, occurred_at=None, due_at=None,
                      created_at=None, name=None, date=None),
                      "record", "semantic", 1.0 - i / 1000) for i in range(500)]
    kept = fit_rows(rows, NOW, 5000)
    assert 0 < len(kept) < 500
    assert kept == rows[:len(kept)]                      # best first, a prefix
    assert len(json.dumps(rows_to_json(kept, NOW), default=str)) <= 5000
    assert fit_rows(rows[:3], NOW, 5000) == rows[:3]     # small sets pass whole
