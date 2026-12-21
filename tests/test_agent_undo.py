"""Undo a run: walk its journaled write steps backwards and reverse each one,
skipping (not clobbering) anything the user changed since."""
from __future__ import annotations

import os
import time

import pytest

from io_assistant.agent.audit import AgentAudit
from io_assistant.agent.types import AgentTurn
from io_assistant.agent.undo import UndoError, prune_undo, undo_run
from io_assistant.db import models as m

from tests.test_agent_grants import _home, _loop
from tests.test_agent_loop import ScriptedBackend, call


def _do(db, home, turns):
    loop = _loop(home, ScriptedBackend(turns + [AgentTurn("done", [])]), audit=AgentAudit(db))
    res = loop.run("change things")
    while res.status == "paused":
        res = loop.resume(approve=True)
    db.flush()
    assert res.status == "done"
    return res.run_id


@pytest.mark.skipif(os.name == "nt", reason="delete uses the XDG trash")
def test_undo_reverses_every_kind_of_write(db, tmp_path):
    home = _home(tmp_path)
    d = home / "Documents"
    (d / "old.txt").write_text("keep me\n")
    run_id = _do(db, home, [
        AgentTurn("", [call("read_file", path="~/Documents/notes/todo.md")]),
        AgentTurn("", [call("edit_file", "c2", path="~/Documents/notes/todo.md",
                            old="- milk", new="- eggs")]),
        AgentTurn("", [call("make_dir", "c3", path="~/Documents/archive/2026")]),
        AgentTurn("", [call("write_file", "c4", path="~/Documents/archive/2026/a.md",
                            content="new\n")]),
        AgentTurn("", [call("move", "c5", src="~/Documents/notes/todo.md",
                            dst="~/Documents/archive/todo.md")]),
        AgentTurn("", [call("delete", "c6", path="~/Documents/old.txt")]),
    ])
    assert not (d / "old.txt").exists() and (d / "archive/todo.md").exists()

    report = undo_run(db, run_id)
    assert report.conflicts == []
    assert (d / "old.txt").read_text() == "keep me\n"
    assert (d / "notes/todo.md").read_text() == "- milk\n"
    assert not (d / "archive").exists()
    assert not (home / ".local/share/Trash/info/old.txt.trashinfo").exists()
    assert db.get(m.AgentRun, run_id).undone_at is not None


def test_undo_skips_files_the_user_changed_since(db, tmp_path):
    home = _home(tmp_path)
    run_id = _do(db, home, [
        AgentTurn("", [call("write_file", path="~/Documents/notes/new.md", content="io\n")]),
    ])
    (home / "Documents/notes/new.md").write_text("user kept writing\n")
    report = undo_run(db, run_id)
    assert (home / "Documents/notes/new.md").read_text() == "user kept writing\n"
    assert len(report.conflicts) == 1 and "changed since" in report.conflicts[0]


def test_undo_twice_is_refused(db, tmp_path):
    home = _home(tmp_path)
    run_id = _do(db, home, [
        AgentTurn("", [call("write_file", path="~/Documents/notes/new.md", content="io\n")]),
    ])
    undo_run(db, run_id)
    with pytest.raises(UndoError, match="already undone"):
        undo_run(db, run_id)


def test_undo_unknown_run(db):
    with pytest.raises(UndoError, match="no agent run"):
        undo_run(db, 987654321)


def test_prune_removes_old_run_folders_only(tmp_path):
    root = tmp_path / "undo"
    (root / "1").mkdir(parents=True)
    (root / "2").mkdir()
    old = time.time() - 10 * 86400
    os.utime(root / "1", (old, old))
    prune_undo(root, keep_days=7)
    assert not (root / "1").exists() and (root / "2").exists()
