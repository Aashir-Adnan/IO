"""The loop's write authorization: a write outside the run's grants pauses the
run with a grant request; approve adds the grant and the call runs; deny tells
the model and the run goes on. All deterministic — the model never grants."""
from __future__ import annotations

from sqlalchemy import select

from io_assistant.agent.audit import AgentAudit
from io_assistant.agent.fs import FsTools
from io_assistant.agent.loop import AgentLoop
from io_assistant.agent.types import AgentTurn, ToolCall
from io_assistant.config import AgentConfig, FilesConfig
from io_assistant.db import models as m
from io_assistant.files.paths import AccessGate

from tests.test_agent_loop import ScriptedBackend, call


def _loop(home, be, audit=None, **cfg):
    files = FilesConfig(allowlist_roots=[str(home / "Documents")])
    tools = FsTools(AccessGate(files), files, AgentConfig(**cfg),
                    registered_keys=lambda: set(), home=home, undo_root=home / ".undo")
    return AgentLoop(be, tools, config=AgentConfig(**cfg), audit=audit)


def _home(tmp_path):
    (tmp_path / "Documents" / "notes").mkdir(parents=True)
    (tmp_path / "Documents" / "notes" / "todo.md").write_text("- milk\n")
    return tmp_path


def test_write_tools_are_offered_when_writes_enabled(tmp_path):
    be = ScriptedBackend([AgentTurn("ok", [])])
    _loop(_home(tmp_path), be).run("hi")
    assert {"write_file", "edit_file", "make_dir", "move", "delete"} <= set(be.tool_names[0])


def test_read_only_config_offers_and_runs_no_writes(tmp_path):
    home = _home(tmp_path)
    be = ScriptedBackend([AgentTurn("", [call("write_file", path="~/Documents/notes/a.md",
                                              content="x")]),
                          AgentTurn("done", [])])
    res = _loop(home, be, writes=False).run("write a")
    assert "write_file" not in be.tool_names[0]
    assert res.status == "done" and not (home / "Documents/notes/a.md").exists()
    assert res.steps[0].ok is False


def test_first_write_pauses_for_a_grant_then_runs_on_approve(tmp_path):
    home = _home(tmp_path)
    be = ScriptedBackend([
        AgentTurn("", [call("write_file", path="~/Documents/notes/plan.md", content="p\n")]),
        AgentTurn("", [call("write_file", "c2", path="~/Documents/notes/more.md", content="m\n")]),
        AgentTurn("Wrote both.", []),
    ])
    loop = _loop(home, be)
    res = loop.run("write my plan")
    assert res.status == "paused"
    assert res.pending.kind == "grant"
    assert res.pending.folder == str(home / "Documents" / "notes")
    assert res.pending.call.name == "write_file"
    assert not (home / "Documents/notes/plan.md").exists()        # nothing ran yet

    res = loop.resume(approve=True)
    assert res.status == "done" and res.answer == "Wrote both."
    assert (home / "Documents/notes/plan.md").read_text() == "p\n"
    assert (home / "Documents/notes/more.md").read_text() == "m\n"   # grant reused, no pause
    assert [s.name for s in res.steps] == ["write_file", "write_file"]


def test_deny_tells_the_model_and_the_run_continues(tmp_path):
    home = _home(tmp_path)
    be = ScriptedBackend([
        AgentTurn("", [call("delete", path="~/Documents/notes/todo.md")]),
        AgentTurn("Okay, I left it.", []),
    ])
    loop = _loop(home, be)
    assert loop.run("delete my todo").status == "paused"
    res = loop.resume(approve=False)
    assert res.status == "done" and res.answer == "Okay, I left it."
    assert (home / "Documents/notes/todo.md").exists()
    tool_msg = [x for x in be.seen[-1] if x["role"] == "tool"][-1]
    assert "declined" in tool_msg["content"]
    assert res.steps[0].ok is False


def test_move_across_folders_asks_for_each_folder(tmp_path):
    home = _home(tmp_path)
    (home / "Documents" / "archive").mkdir()
    be = ScriptedBackend([
        AgentTurn("", [call("move", src="~/Documents/notes/todo.md",
                            dst="~/Documents/archive/todo.md")]),
        AgentTurn("Moved.", []),
    ])
    loop = _loop(home, be)
    first = loop.run("archive my todo")
    assert first.pending.folder == str(home / "Documents/notes")
    second = loop.resume(approve=True)
    assert second.status == "paused" and second.pending.folder == str(home / "Documents/archive")
    res = loop.resume(approve=True)
    assert res.status == "done" and (home / "Documents/archive/todo.md").exists()


def test_reads_never_pause(tmp_path):
    home = _home(tmp_path)
    be = ScriptedBackend([AgentTurn("", [call("read_file", path="~/Documents/notes/todo.md")]),
                          AgentTurn("milk", [])])
    assert _loop(home, be).run("todo?").status == "done"


def test_a_bad_write_call_errors_without_asking(tmp_path):
    home = _home(tmp_path)
    be = ScriptedBackend([AgentTurn("", [call("write_file", path="/etc/x", content="x")]),
                          AgentTurn("can't", [])])
    res = _loop(home, be).run("write /etc/x")
    assert res.status == "done" and res.steps[0].ok is False


def test_paused_time_does_not_count_against_the_wall_budget(tmp_path):
    home = _home(tmp_path)
    t = [0.0]
    be = ScriptedBackend([
        AgentTurn("", [call("write_file", path="~/Documents/notes/a.md", content="a")]),
        AgentTurn("done", []),
    ])
    files = FilesConfig(allowlist_roots=[str(home / "Documents")])
    tools = FsTools(AccessGate(files), files, AgentConfig(), registered_keys=lambda: set(),
                    home=home, undo_root=home / ".undo")
    loop = AgentLoop(be, tools, config=AgentConfig(max_wall_s=10), clock=lambda: t[0])
    assert loop.run("a").status == "paused"
    t[0] = 1000.0                                   # user took a long time to answer
    assert loop.resume(approve=True).status == "done"


def test_grants_and_undo_journal_are_audited(db, tmp_path):
    home = _home(tmp_path)
    be = ScriptedBackend([
        AgentTurn("", [call("read_file", path="~/Documents/notes/todo.md")]),
        AgentTurn("", [call("edit_file", "c2", path="~/Documents/notes/todo.md",
                            old="- milk", new="- eggs")]),
        AgentTurn("Changed.", []),
    ])
    loop = _loop(home, be, audit=AgentAudit(db))
    paused = loop.run("milk to eggs")
    db.flush()
    assert db.get(m.AgentRun, paused.run_id).status == "paused"
    res = loop.resume(approve=True)
    db.flush()
    run = db.get(m.AgentRun, res.run_id)
    assert run.status == "done" and run.grants == [str(home / "Documents/notes")]
    steps = db.execute(select(m.AgentStep).where(m.AgentStep.run_id == run.id)
                       .order_by(m.AgentStep.seq)).scalars().all()
    assert [s.tool for s in steps] == ["read_file", "edit_file"]
    assert steps[0].undo is None
    assert steps[1].undo["op"] == "overwrite" and steps[1].approved_by_user is True
    assert steps[1].pre_image_path == steps[1].undo["pre"]
    assert steps[1].pre_image_path.startswith(str(home / ".undo" / str(run.id)))
