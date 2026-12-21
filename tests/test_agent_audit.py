"""Agent audit log: every run and tool step is recorded (real DB)."""
from __future__ import annotations

from sqlalchemy import inspect, select

from io_assistant.agent.audit import AgentAudit
from io_assistant.db import models as m


def test_tables_exist(engine):
    names = set(inspect(engine).get_table_names())
    assert {"agent_runs", "agent_steps"} <= names


def test_run_lifecycle_and_steps(db):
    audit = AgentAudit(db)
    run = audit.start("summarise my lease", model="qwen3:4b")
    audit.step(run, tool="read_file", args={"path": "~/a.md"},
               ok=True, result="1\tRent is $1200.\n" * 100)
    audit.step(run, tool="grep", args={"pattern": "(["}, ok=False,
               result="bad regular expression")
    audit.finish(run, status="done", answer="Rent is $1200.")
    db.flush()

    got = db.execute(select(m.AgentRun).where(m.AgentRun.id == run.id)).scalar_one()
    assert got.status == "done" and got.answer == "Rent is $1200."
    assert got.ended_at is not None and got.model == "qwen3:4b"
    steps = db.execute(select(m.AgentStep).where(m.AgentStep.run_id == run.id)
                       .order_by(m.AgentStep.seq)).scalars().all()
    assert [s.seq for s in steps] == [1, 2]
    assert steps[0].args == {"path": "~/a.md"} and steps[0].ok is True
    assert len(steps[0].result_digest) <= 500            # digest, not the whole file
    assert steps[1].ok is False


def test_agent_tables_are_not_synced():
    from io_assistant.db.models import SYNCED_CLASSES
    assert m.AgentRun not in SYNCED_CLASSES and m.AgentStep not in SYNCED_CLASSES
