"""Chat: copy phrasings (no model), the soft access ask end to end, diffs, and
the hard stops' dead-end-free replies. Real Postgres, temp dirs only."""
import datetime as dt

import pytest

from tests.conftest import requires_db
from io_assistant.agent.types import AgentTurn, ToolCall
from io_assistant.db import models as m
from io_assistant.orchestrator import Orchestrator, PendingAgent

NOW = dt.datetime(2026, 12, 23, 12, 0, tzinfo=dt.timezone.utc)


def call(name, i="c1", **args):
    return ToolCall(id=i, name=name, args=args)


@pytest.fixture
def world(tmp_path, config, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    docs = tmp_path / "Documents"
    (docs / "Backup").mkdir(parents=True)
    (docs / "Notes").mkdir()
    (docs / "Notes" / "todo.txt").write_text("buy milk\n")
    pics = tmp_path / "Pictures" / "Holiday"
    pics.mkdir(parents=True)
    (pics / "a.txt").write_text("beach\n")
    (pics / "b.bin").write_bytes(bytes(range(256)) * 10)
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "id_ed25519").write_text("PRIVATE")
    config.files.enabled = True
    config.files.allowlist_roots = [str(docs)]
    config.agent.enabled = True
    config.agent.writes = True
    monkeypatch.setattr("io_assistant.agent.UNDO_ROOT", tmp_path / ".undo")
    stub = type("E", (), {"embed_one": lambda self, t: [0.0] * 768,
                          "embed": lambda self, ts: [[0.0] * 768 for _ in ts]})
    import io_assistant.orchestrator as o
    monkeypatch.setattr(o, "Embedder", lambda cfg: stub())
    return tmp_path


def orch(db, config, fake_backend):
    fake_backend.set_intent("unknown")
    return Orchestrator(config, session_factory=lambda: db, backend=fake_backend)


@requires_db
def test_copy_inside_roots_is_deterministic_and_asks_once(db, config, fake_backend, world):
    o = orch(db, config, fake_backend)
    gate = o.handle("copy my Notes folder to Backup", captured_at=NOW)
    assert gate.intent_kind == "gate" and isinstance(gate.pending, PendingAgent)
    assert gate.gate_kind == "grant"
    assert not (world / "Documents/Backup/Notes").exists()      # nothing before the yes
    done = o.handle("yes", pending=gate.pending)
    assert (world / "Documents/Backup/Notes/todo.txt").read_text() == "buy milk\n"
    assert (world / "Documents/Notes/todo.txt").exists()
    assert done.message.startswith("Copied Notes (1 file")
    assert "agent_step" not in fake_backend.calls               # no model call at all
    assert "undo" in done.message.lower()


@requires_db
def test_soft_access_outside_the_roots_then_continues(db, config, fake_backend, world):
    o = orch(db, config, fake_backend)
    r = o.handle("copy my Holiday folder to Backup", captured_at=NOW)
    assert r.intent_kind == "gate" and r.gate_kind == "access"
    assert "~/Pictures/Holiday" in r.message
    assert "can't" not in r.message.lower()
    r = o.handle("yes", pending=r.pending)                       # allow for this task
    assert r.intent_kind == "gate" and r.gate_kind == "grant"    # Backup change, as today
    r = o.handle("yes", pending=r.pending)
    assert (world / "Documents/Backup/Holiday/b.bin").read_bytes() == bytes(range(256)) * 10
    assert r.message.startswith("Copied Holiday (2 files")


@requires_db
def test_always_allow_registers_the_folder_as_a_location(db, config, fake_backend, world):
    o = orch(db, config, fake_backend)
    r = o.handle("copy my Holiday folder to Backup", captured_at=NOW)
    r = o.handle("always", pending=r.pending)
    assert r.gate_kind == "grant"
    roots = [n.path for n in db.query(m.FileNode).filter(m.FileNode.registered_root)]
    assert str(world / "Pictures/Holiday") in roots


@requires_db
def test_declining_access_changes_nothing_and_gives_the_manual_way(db, config, fake_backend, world):
    o = orch(db, config, fake_backend)
    r = o.handle("copy my Holiday folder to Backup", captured_at=NOW)
    r = o.handle("no", pending=r.pending)
    assert not (world / "Documents/Backup/Holiday").exists()
    assert "cp -a" in r.message


@requires_db
def test_ambiguous_name_asks_which_one(db, config, fake_backend, world):
    (world / "Documents/Holiday").mkdir()
    o = orch(db, config, fake_backend)
    r = o.handle("copy my Holiday folder to Backup", captured_at=NOW)
    assert r.intent_kind != "gate"
    assert "which one" in r.message and "1." in r.message and "2." in r.message


@requires_db
def test_credential_folder_is_a_hard_stop_with_a_command(db, config, fake_backend, world):
    o = orch(db, config, fake_backend)
    r = o.handle("copy ~/.ssh to Backup", captured_at=NOW)
    assert r.intent_kind == "answer"                             # no ask, no button
    assert "cp -a" in r.message and "I can't copy that" in r.message
    assert not (world / "Documents/Backup/.ssh").exists()


@requires_db
def test_duplicate_a_file_beside_itself(db, config, fake_backend, world):
    o = orch(db, config, fake_backend)
    g = o.handle("duplicate todo.txt", captured_at=NOW)
    r = o.handle("yes", pending=g.pending)
    assert (world / "Documents/Notes/todo copy.txt").read_text() == "buy milk\n"
    assert "todo copy.txt" in r.message


@requires_db
def test_model_path_read_outside_roots_asks_then_answers(db, config, fake_backend, world):
    o = orch(db, config, fake_backend)
    fake_backend.set_agent_turns([
        AgentTurn("", [call("read_file", path=str(world / "Pictures/Holiday/a.txt"))]),
        AgentTurn("It says: beach.", []),
    ])
    gate = o.handle("what does the a.txt in my holiday pictures say, tell me in words", captured_at=NOW)
    assert gate.gate_kind == "access"
    done = o.handle("yes", pending=gate.pending)
    assert done.message.startswith("It says: beach.")


@requires_db
def test_edit_shows_a_short_diff(db, config, fake_backend, world):
    o = orch(db, config, fake_backend)
    f = world / "Documents/Notes/todo.txt"
    fake_backend.set_agent_turns([
        AgentTurn("", [call("read_file", path=str(f))]),
        AgentTurn("", [call("edit_file", i="c2", path=str(f), old="milk", new="oat milk")]),
        AgentTurn("Changed milk to oat milk.", []),
    ])
    gate = o.handle("in my todo file change milk to oat milk please, thanks a lot", captured_at=NOW)
    done = o.handle("yes", pending=gate.pending)
    assert f.read_text() == "buy oat milk\n"
    assert "```diff" in done.message and "+buy oat milk" in done.message
