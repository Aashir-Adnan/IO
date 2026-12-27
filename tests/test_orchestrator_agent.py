"""Phase 4: the chat hands work the planner can't place to the agent loop.

Routing is deterministic Python: an `unknown` plan step, or a file step the
file index can't satisfy, runs the agent. A write pauses the run for a
per-folder grant, surfaced as a chat gate; the reply resumes it."""
import datetime as dt

import pytest

from tests.conftest import requires_db
from io_assistant.agent.types import AgentTurn, ToolCall
from io_assistant.orchestrator import Orchestrator, PendingAgent

NOW = dt.datetime(2026, 12, 13, 12, 0, tzinfo=dt.timezone.utc)


def _stub_embedders(monkeypatch):
    stub = type("E", (), {"embed_one": lambda self, t: [0.0] * 768,
                          "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})
    import io_assistant.orchestrator as o
    monkeypatch.setattr(o, "Embedder", lambda cfg: stub())


@pytest.fixture
def docs(tmp_path, config, monkeypatch):
    d = tmp_path / "Documents"
    d.mkdir()
    (d / "todo.md").write_text("- buy milk\n")
    config.files.allowlist_roots = [str(d)]
    config.agent.enabled = True
    config.agent.writes = True
    monkeypatch.setattr("io_assistant.agent.UNDO_ROOT", tmp_path / "undo")
    return d


def _orch(db, config, fake_backend, monkeypatch):
    _stub_embedders(monkeypatch)
    fake_backend.set_intent("unknown")
    return Orchestrator(config, session_factory=lambda: db, backend=fake_backend)


def call(name, i="c1", **args):
    return ToolCall(id=i, name=name, args=args)


@requires_db
def test_unplaceable_message_goes_to_the_agent(db, config, fake_backend, docs, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch)
    fake_backend.set_agent_turns([AgentTurn("I can't tell jokes about files.", [])])
    res = o.handle("tell me something about my week ahead in files", captured_at=NOW)
    assert res.intent == "agent"
    assert res.message == "I can't tell jokes about files."
    assert "didn't catch" not in res.message
    assert "agent_step" in fake_backend.calls


@requires_db
def test_agent_disabled_keeps_the_old_fallback(db, config, fake_backend, docs, monkeypatch):
    config.agent.enabled = False
    o = _orch(db, config, fake_backend, monkeypatch)
    res = o.handle("write me a poem", captured_at=NOW)
    assert res.intent == "unknown"
    assert "agent_step" not in fake_backend.calls


@requires_db
def test_agent_write_asks_in_chat_then_resumes_on_yes(db, config, fake_backend, docs, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch)
    target = docs / "notes.txt"
    fake_backend.set_agent_turns([
        AgentTurn("", [call("write_file", path=str(target), content="hello\n")]),
        AgentTurn("Created notes.txt in Documents.", []),
    ])
    gate = o.handle("make a notes.txt in my documents saying hello", captured_at=NOW)
    assert gate.intent_kind == "gate"
    assert isinstance(gate.pending, PendingAgent)
    assert str(docs) in gate.message
    assert not target.exists()                        # nothing written before the yes

    done = o.handle("yes", pending=gate.pending)
    assert target.read_text() == "hello\n"
    assert "Created notes.txt" in done.message
    assert "undo" in done.message.lower()
    assert done.pending is None


@requires_db
def test_declining_the_grant_changes_nothing(db, config, fake_backend, docs, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch)
    target = docs / "notes.txt"
    fake_backend.set_agent_turns([
        AgentTurn("", [call("write_file", path=str(target), content="hello\n")]),
        AgentTurn("OK, I left your files alone.", []),
    ])
    gate = o.handle("make a notes.txt in my documents", captured_at=NOW)
    res = o.handle("no", pending=gate.pending)
    assert not target.exists()
    assert res.pending is None


@requires_db
def test_agent_steps_are_reported_as_progress(db, config, fake_backend, docs, monkeypatch):
    o = _orch(db, config, fake_backend, monkeypatch)
    fake_backend.set_agent_turns([
        AgentTurn("", [call("read_file", path=str(docs / "todo.md"))]),
        AgentTurn("You need to buy milk.", []),
    ])
    stages = []
    o.handle("what's on my todo list file?", captured_at=NOW,
             on_progress=lambda s, d: stages.append(s))
    assert "Reading your files" in stages


@requires_db
def test_folder_the_index_cant_find_says_where_it_looked(
        db, config, fake_backend, docs, monkeypatch):
    # 2026-12-25: a missed open used to go to the agent, which described folders in
    # text ("only searched Documents"). Now: where IO looked, and how to add a folder.
    config.files.enabled = True
    o = _orch(db, config, fake_backend, monkeypatch)
    fake_backend.set_intent("file")
    fake_backend.set_agent_turns([AgentTurn("Your Zebra folder isn't anywhere I can reach.", [])])
    res = o.handle("open the folder called Zebra", captured_at=NOW)
    assert res.intent == "file" and "couldn't find" in res.message
    assert "remember <path>" in res.message
    assert "agent_step" not in fake_backend.calls
