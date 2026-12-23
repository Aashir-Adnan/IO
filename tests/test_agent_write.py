"""Agent write tools (phase 2): deterministic, gated, read-before-write,
pre-images for undo, delete goes to the trash."""
from __future__ import annotations

import os

import pytest

from io_assistant.agent.fs import FsTools
from io_assistant.agent.grants import TaskGrants, grant_folder
from io_assistant.agent.tools import TOOLS_BY_NAME, WRITE_TOOLS, ToolError
from io_assistant.agent.write import WriteOutcome
from io_assistant.config import AgentConfig, FilesConfig
from io_assistant.files.paths import AccessGate


@pytest.fixture
def home(tmp_path):
    docs = tmp_path / "Documents"
    (docs / "notes").mkdir(parents=True)
    (docs / "notes" / "todo.md").write_text("- buy milk\n- call Ali\n")
    (docs / "report.pdf").write_bytes(b"%PDF-1.4 fake")
    (tmp_path / "Outside").mkdir()
    (tmp_path / "Outside" / "x.txt").write_text("secret\n")
    return tmp_path


@pytest.fixture
def fs(home):
    files = FilesConfig(allowlist_roots=[str(home / "Documents")])
    t = FsTools(AccessGate(files), files, AgentConfig(), registered_keys=lambda: set(),
                home=home, undo_root=home / ".undo")
    t.begin_run("r1")
    return t


def run(fs, name, **args):
    return fs.run(name, args)


# --- specs ---------------------------------------------------------------
def test_write_tools_are_registered_as_write_kind():
    names = {s.name for s in WRITE_TOOLS}
    assert names == {"write_file", "edit_file", "make_dir", "move", "copy", "delete"}
    assert all(TOOLS_BY_NAME[n].kind == "write" for n in names)


# --- write_file ----------------------------------------------------------
def test_write_new_file(fs, home):
    out = run(fs, "write_file", path="~/Documents/notes/plan.md", content="step 1\nstep 2\n")
    assert isinstance(out, WriteOutcome)
    assert (home / "Documents/notes/plan.md").read_text() == "step 1\nstep 2\n"
    assert "new file" in out.text
    assert out.undo["op"] == "create"


def test_overwrite_requires_reading_first(fs, home):
    with pytest.raises(ToolError, match="read_file"):
        run(fs, "write_file", path="~/Documents/notes/todo.md", content="gone\n")
    assert "milk" in (home / "Documents/notes/todo.md").read_text()


def test_overwrite_after_read_keeps_a_pre_image(fs, home):
    run(fs, "read_file", path="~/Documents/notes/todo.md")
    out = run(fs, "write_file", path="~/Documents/notes/todo.md", content="- done\n")
    assert (home / "Documents/notes/todo.md").read_text() == "- done\n"
    assert out.undo["op"] == "overwrite"
    pre = out.undo["pre"]
    assert pre.startswith(str(home / ".undo" / "r1"))
    assert open(pre).read() == "- buy milk\n- call Ali\n"


def test_overwrite_refused_if_file_changed_since_read(fs, home):
    run(fs, "read_file", path="~/Documents/notes/todo.md")
    (home / "Documents/notes/todo.md").write_text("changed by the user\n")
    with pytest.raises(ToolError, match="changed since"):
        run(fs, "write_file", path="~/Documents/notes/todo.md", content="x\n")


def test_write_needs_an_existing_folder(fs):
    with pytest.raises(ToolError, match="make_dir"):
        run(fs, "write_file", path="~/Documents/new/plan.md", content="x")


def test_write_outside_roots_is_refused(fs, home):
    with pytest.raises(ToolError, match="access denied"):
        run(fs, "write_file", path="~/Outside/y.txt", content="x")
    assert not (home / "Outside/y.txt").exists()


def test_write_refuses_document_formats(fs):
    with pytest.raises(ToolError, match="pdf"):
        run(fs, "write_file", path="~/Documents/new.pdf", content="x")


def test_successive_edits_need_no_reread(fs, home):
    run(fs, "write_file", path="~/Documents/notes/plan.md", content="a\n")
    run(fs, "edit_file", path="~/Documents/notes/plan.md", old="a", new="b")
    run(fs, "edit_file", path="~/Documents/notes/plan.md", old="b", new="c")
    assert (home / "Documents/notes/plan.md").read_text() == "c\n"


# --- edit_file -----------------------------------------------------------
def test_edit_replaces_exactly_one_occurrence(fs, home):
    run(fs, "read_file", path="~/Documents/notes/todo.md")
    out = run(fs, "edit_file", path="~/Documents/notes/todo.md",
              old="- call Ali", new="- call Ali about the lease")
    assert (home / "Documents/notes/todo.md").read_text() == \
        "- buy milk\n- call Ali about the lease\n"
    assert out.undo["op"] == "overwrite"


def test_edit_requires_reading_first(fs):
    with pytest.raises(ToolError, match="read_file"):
        run(fs, "edit_file", path="~/Documents/notes/todo.md", old="milk", new="eggs")


def test_edit_missing_text_hints_at_line_numbers(fs):
    run(fs, "read_file", path="~/Documents/notes/todo.md")
    with pytest.raises(ToolError, match="line numbers"):
        run(fs, "edit_file", path="~/Documents/notes/todo.md",
            old="     1\t- buy milk", new="- buy eggs")


def test_edit_ambiguous_text_is_refused(fs, home):
    (home / "Documents/notes/dup.md").write_text("x\nx\n")
    run(fs, "read_file", path="~/Documents/notes/dup.md")
    with pytest.raises(ToolError, match="2 times"):
        run(fs, "edit_file", path="~/Documents/notes/dup.md", old="x", new="y")


# --- make_dir / move / delete ---------------------------------------------
def test_make_dir_records_the_topmost_created_folder(fs, home):
    out = run(fs, "make_dir", path="~/Documents/a/b/c")
    assert (home / "Documents/a/b/c").is_dir()
    assert out.undo == {"op": "mkdir", "path": str(home / "Documents/a")}


def test_move_renames_and_never_overwrites(fs, home):
    out = run(fs, "move", src="~/Documents/notes/todo.md", dst="~/Documents/todo-old.md")
    assert (home / "Documents/todo-old.md").exists()
    assert not (home / "Documents/notes/todo.md").exists()
    assert out.undo["op"] == "move"
    (home / "Documents/notes/todo.md").write_text("new\n")
    with pytest.raises(ToolError, match="already exists"):
        run(fs, "move", src="~/Documents/notes/todo.md", dst="~/Documents/todo-old.md")


def test_move_out_of_roots_is_refused(fs, home):
    with pytest.raises(ToolError, match="access denied"):
        run(fs, "move", src="~/Documents/notes/todo.md", dst="~/Outside/todo.md")
    assert (home / "Documents/notes/todo.md").exists()


@pytest.mark.skipif(os.name == "nt", reason="XDG trash is POSIX")
def test_delete_moves_to_the_trash(fs, home):
    out = run(fs, "delete", path="~/Documents/notes/todo.md")
    assert not (home / "Documents/notes/todo.md").exists()
    trashed = home / ".local/share/Trash/files/todo.md"
    info = home / ".local/share/Trash/info/todo.md.trashinfo"
    assert trashed.read_text().startswith("- buy milk")
    assert f"Path={home / 'Documents/notes/todo.md'}" in info.read_text()
    assert out.undo == {"op": "trash", "path": str(home / "Documents/notes/todo.md"),
                        "trashed": str(trashed), "info": str(info)}


@pytest.mark.skipif(os.name == "nt", reason="XDG trash is POSIX")
def test_delete_name_clash_in_trash_gets_a_suffix(fs, home):
    run(fs, "delete", path="~/Documents/notes/todo.md")
    (home / "Documents/notes/todo.md").write_text("again\n")
    out = run(fs, "delete", path="~/Documents/notes/todo.md")
    assert out.undo["trashed"].endswith("todo.2.md")


def test_cannot_delete_an_allowlist_root(fs):
    with pytest.raises(ToolError, match="root"):
        run(fs, "delete", path="~/Documents")


def test_hard_denied_dirs_are_unreachable(home):
    (home / ".mozilla").mkdir()
    files = FilesConfig(allowlist_roots=[str(home)])
    t = FsTools(AccessGate(files), files, AgentConfig(), registered_keys=lambda: set(),
                home=home, undo_root=home / ".undo2")
    with pytest.raises(ToolError, match="off-limits"):
        t.run("list_dir", {"path": "~/.mozilla"})
    with pytest.raises(ToolError, match="off-limits"):
        t.run("read_file", {"path": "~/.undo2/x"})


# --- grant folders ---------------------------------------------------------
def test_write_folders_are_parents_inside_reach(fs, home):
    docs = home / "Documents"
    assert fs.write_folders("write_file", {"path": "~/Documents/notes/x.md", "content": ""}) \
        == [docs / "notes"]
    assert fs.write_folders("make_dir", {"path": "~/Documents/a/b"}) == [docs]
    assert fs.write_folders("move", {"src": "~/Documents/notes/todo.md",
                                     "dst": "~/Documents/x.md"}) == [docs / "notes", docs]


def test_grant_folder_never_climbs_above_reach(tmp_path):
    f = tmp_path / "reg" / "file.txt"
    reachable = lambda p: p == f
    assert grant_folder(f, reachable) == f


def test_task_grants_cover_subfolders_only(tmp_path):
    g = TaskGrants()
    g.add(tmp_path / "a")
    assert g.covers(tmp_path / "a" / "b" / "c.txt")
    assert g.covers(tmp_path / "a")
    assert not g.covers(tmp_path / "ab" / "x")
    assert g.as_list() == [str(tmp_path / "a")]


def test_make_dir_on_an_existing_folder_needs_no_grant(fs, home):
    assert fs.write_folders("make_dir", {"path": "~/Documents"}) == []
    assert fs.write_folders("make_dir", {"path": "~/Documents/notes"}) == []
