import datetime as dt
import types

from io_assistant.query.retrieve import RetrievedRow
from io_assistant.query.rank import rank

NOW = dt.datetime(2026, 9, 8, 12, 0, tzinfo=dt.timezone.utc)


def _row(rid, title, days_ago, created=None):
    return types.SimpleNamespace(
        id=rid, title=title,
        occurred_at=NOW - dt.timedelta(days=days_ago), due_at=None,
        created_at=created or (NOW - dt.timedelta(days=days_ago)),
    )


def test_both_provenance_and_recency_win():
    recent_both = RetrievedRow(_row(1, "recent+both", 1), "record", "both", 0.1)
    old_structured = RetrievedRow(_row(2, "old", 200), "record", "structured", None)
    semantic_only = RetrievedRow(_row(3, "sem", 2), "record", "semantic", 0.2)
    out = rank([[recent_both, old_structured], [semantic_only]], NOW)
    assert [r.obj.id for r in out][0] == 1
    assert len(out) == 3


def test_dedupe_keeps_both():
    a = RetrievedRow(_row(9, "x", 1), "record", "structured", None)
    b = RetrievedRow(_row(9, "x", 1), "record", "semantic", 0.05)
    out = rank([[a], [b]], NOW)
    assert len(out) == 1 and out[0].provenance == "both"


def test_no_count_cap_threshold_keeps_every_relevant_row():
    """60 relevant semantic rows (cosine similarity 0.5-0.8) all survive; 40
    unrelated ones (similarity ~0.3) are dropped. No top-N."""
    rel = [RetrievedRow(_row(i, "r", i % 90), "record", "semantic", 0.5 - i * 0.004)
           for i in range(60)]
    unrel = [RetrievedRow(_row(100 + i, "u", 1), "record", "semantic", 0.7 + i * 0.001)
             for i in range(40)]
    out = rank([rel + unrel], NOW, min_score=0.45)
    assert {r.obj.id for r in out} == set(range(60))


def test_structured_and_overdue_rows_survive_the_threshold():
    exact = RetrievedRow(_row(1, "exact", 400), "record", "structured", None)
    both = RetrievedRow(_row(2, "both", 400), "record", "both", 0.95)
    od = RetrievedRow(types.SimpleNamespace(
        id=3, title="od", status="open", occurred_at=None, created_at=NOW,
        due_at=NOW - dt.timedelta(days=3)), "record", "semantic", 0.99)
    weak = RetrievedRow(_row(4, "weak", 1), "record", "semantic", 0.9)
    out = rank([[exact, both, od, weak]], NOW, min_score=0.45)
    assert {r.obj.id for r in out} == {1, 2, 3}


class _Rec:
    def __init__(self, **kw):
        base = dict(occurred_at=None, due_at=None, created_at=NOW,
                    status=None, id=1)
        base.update(kw)
        self.__dict__.update(base)


def test_overdue_open_task_outranks_a_fresh_note():
    overdue = RetrievedRow(_Rec(id=1, status="open",
        due_at=NOW - dt.timedelta(days=4)), "record", "structured", None)
    fresh = RetrievedRow(_Rec(id=2, created_at=NOW), "record", "structured", None)
    ranked = rank([[overdue, fresh]], NOW)
    assert ranked[0].obj.id == 1
    assert ranked[0].components.get("overdue", 0) > 0


def test_not_yet_due_open_task_gets_no_overdue_bump():
    soon = RetrievedRow(_Rec(id=3, status="open",
        due_at=NOW + dt.timedelta(days=2)), "record", "structured", None)
    ranked = rank([[soon]], NOW)
    assert ranked[0].components["overdue"] == 0


def test_done_overdue_task_gets_no_overdue_bump():
    done = RetrievedRow(_Rec(id=4, status="done",
        due_at=NOW - dt.timedelta(days=9)), "record", "structured", None)
    ranked = rank([[done]], NOW)
    assert ranked[0].components["overdue"] == 0
