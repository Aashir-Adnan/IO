"""The agent's copy tool: files and whole trees, never overwrites, undoable,
bounded, symlink-safe, binary-safe. Every tree is a temp dir."""
from __future__ import annotations

import hashlib
import os

import pytest

from io_assistant.agent.fs import FsTools
from io_assistant.agent.tools import TOOLS_BY_NAME, WRITE_TOOLS, ToolError
from io_assistant.agent.undo import _reverse, UndoReport
from io_assistant.config import AgentConfig, FilesConfig
from io_assistant.files.paths import AccessGate


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture
def home(tmp_path):
    d = tmp_path / "Documents"
    (d / "Photos" / "2024").mkdir(parents=True)
    (d / "Photos" / "a.jpg").write_bytes(os.urandom(5000))
    (d / "Photos" / "2024" / "b.png").write_bytes(b"\x89PNG\r\n\x1a\n" + os.urandom(3000))
    (d / "Photos" / "notes.txt").write_text("trip notes\n")
    (d / "report.pdf").write_bytes(b"%PDF-1.4 " + os.urandom(2000))
    (d / "Backup").mkdir()
    return tmp_path


def make(home, **agent):
    files = FilesConfig(allowlist_roots=[str(home / "Documents")])
    t = FsTools(AccessGate(files), files, AgentConfig(**agent), registered_keys=lambda: set(),
                home=home, undo_root=home / ".undo")
    t.begin_run("r1")
    return t


def run(t, **a):
    return t.run("copy", a)


def test_copy_is_a_write_tool():
    assert "copy" in {s.name for s in WRITE_TOOLS}
    assert TOOLS_BY_NAME["copy"].kind == "write"


def test_copy_file_into_an_existing_folder_keeps_the_name(home):
    t = make(home)
    out = run(t, src="~/Documents/report.pdf", dst="~/Documents/Backup")
    d = home / "Documents/Backup/report.pdf"
    assert sha(d) == sha(home / "Documents/report.pdf")          # binary-safe
    assert (home / "Documents/report.pdf").exists()               # a copy, not a move
    assert "1 file" in out.text and str(d) in out.text
    assert out.undo["op"] == "copy"


def test_copy_preserves_timestamps(home):
    src = home / "Documents/report.pdf"
    os.utime(src, (1_600_000_000, 1_600_000_123))
    run(make(home), src=str(src), dst="~/Documents/Backup")
    assert (home / "Documents/Backup/report.pdf").stat().st_mtime == 1_600_000_123


def test_copy_file_to_a_new_name(home):
    run(make(home), src="~/Documents/report.pdf", dst="~/Documents/Backup/report-old.pdf")
    assert (home / "Documents/Backup/report-old.pdf").exists()


def test_copy_folder_recursively_with_hashes_and_size_report(home):
    out = run(make(home), src="~/Documents/Photos", dst="~/Documents/Backup")
    for rel in ("a.jpg", "2024/b.png", "notes.txt"):
        assert sha(home / "Documents/Backup/Photos" / rel) == sha(home / "Documents/Photos" / rel)
    assert "3 files" in out.text and "KB" in out.text
    assert (home / "Documents/Photos/a.jpg").exists()


def test_name_clash_never_overwrites_and_picks_a_clear_name(home):
    t = make(home)
    (home / "Documents/Backup/report.pdf").write_bytes(b"precious")
    out = run(t, src="~/Documents/report.pdf", dst="~/Documents/Backup")
    assert (home / "Documents/Backup/report.pdf").read_bytes() == b"precious"
    assert (home / "Documents/Backup/report copy.pdf").exists()
    assert "report copy.pdf" in out.text and "already" in out.text
    out2 = run(t, src="~/Documents/report.pdf", dst="~/Documents/Backup")
    assert (home / "Documents/Backup/report copy 2.pdf").exists()
    assert "copy 2" in out2.text


def test_duplicate_without_dst_copies_beside_the_original(home):
    run(make(home), src="~/Documents/report.pdf")
    assert (home / "Documents/report copy.pdf").exists()
    run(make(home), src="~/Documents/Photos")
    assert (home / "Documents/Photos copy/a.jpg").exists()


def test_explicit_new_path_that_exists_also_gets_a_free_name(home):
    (home / "Documents/Backup/x.txt").write_text("keep")
    run(make(home), src="~/Documents/Photos/notes.txt", dst="~/Documents/Backup/x.txt")
    assert (home / "Documents/Backup/x.txt").read_text() == "keep"
    assert (home / "Documents/Backup/x copy.txt").read_text() == "trip notes\n"


def test_cannot_copy_a_folder_into_itself(home):
    with pytest.raises(ToolError, match="into itself"):
        run(make(home), src="~/Documents/Photos", dst="~/Documents/Photos/2024")


def test_missing_source_and_missing_destination_parent(home):
    t = make(home)
    with pytest.raises(ToolError, match="does not exist"):
        run(t, src="~/Documents/nope.txt", dst="~/Documents/Backup")
    with pytest.raises(ToolError, match="make_dir"):
        run(t, src="~/Documents/report.pdf", dst="~/Documents/NoSuch/deeper/report.pdf")


def test_symlinks_are_not_followed_out_of_the_tree(home):
    secret = home / "secret.txt"
    secret.write_text("outside")
    (home / "Documents/Photos/link.txt").symlink_to(secret)
    (home / "Documents/Photos/dirlink").symlink_to(home)
    out = run(make(home), src="~/Documents/Photos", dst="~/Documents/Backup")
    assert not (home / "Documents/Backup/Photos/link.txt").exists()
    assert not (home / "Documents/Backup/Photos/dirlink").exists()
    assert "2 links skipped" in out.text


def test_credential_files_inside_a_tree_are_skipped(home):
    k = home / "Documents/Photos/server.pem"
    k.write_text("-----BEGIN PRIVATE KEY-----")
    out = run(make(home), src="~/Documents/Photos", dst="~/Documents/Backup")
    assert not (home / "Documents/Backup/Photos/server.pem").exists()
    assert "skipped" in out.text


def test_cap_stops_with_a_clear_message_and_resume_finishes(home):
    t = make(home, copy_max_files=2)
    out = run(t, src="~/Documents/Photos", dst="~/Documents/Backup")
    assert "2 of 3 files" in out.text and "resume" in out.text
    dest = home / "Documents/Backup/Photos"
    assert len(list(p for p in dest.rglob("*") if p.is_file())) == 2
    out2 = run(t, src="~/Documents/Photos", dst=str(dest), resume="yes")
    assert len([p for p in dest.rglob("*") if p.is_file()]) == 3
    assert "1 file" in out2.text and "done" in out2.text.lower()
    for rel in ("a.jpg", "2024/b.png", "notes.txt"):
        assert sha(dest / rel) == sha(home / "Documents/Photos" / rel)


def test_byte_cap_is_enforced_before_copying(home):
    t = make(home, copy_max_bytes=1000)
    with pytest.raises(ToolError, match="too big|larger than"):
        run(t, src="~/Documents/Photos", dst="~/Documents/Backup")
    assert not (home / "Documents/Backup/Photos").exists()


def test_destination_outside_reach_is_refused(home):
    (home / "Elsewhere").mkdir()
    with pytest.raises(ToolError, match="access denied"):
        run(make(home), src="~/Documents/report.pdf", dst=str(home / "Elsewhere"))


def test_write_folders_for_copy_is_the_destination_folder(home):
    t = make(home)
    assert t.write_folders("copy", {"src": "~/Documents/report.pdf",
                                    "dst": "~/Documents/Backup"}) == [home / "Documents/Backup"]
    assert t.write_folders("copy", {"src": "~/Documents/report.pdf"}) == [home / "Documents"]


# --- undo ------------------------------------------------------------------
def test_undo_removes_exactly_what_the_copy_created(home):
    t = make(home)
    (home / "Documents/Backup/mine.txt").write_text("mine")
    out = run(t, src="~/Documents/Photos", dst="~/Documents/Backup")
    rep = UndoReport()
    _reverse(out.undo, rep)
    assert not (home / "Documents/Backup/Photos").exists()
    assert (home / "Documents/Backup/mine.txt").exists()
    assert (home / "Documents/Photos/a.jpg").exists()          # originals untouched
    assert not rep.conflicts


def test_undo_leaves_files_the_user_changed_or_added(home):
    out = run(make(home), src="~/Documents/Photos", dst="~/Documents/Backup")
    dest = home / "Documents/Backup/Photos"
    (dest / "notes.txt").write_text("edited since")
    (dest / "extra.txt").write_text("added since")
    rep = UndoReport()
    _reverse(out.undo, rep)
    assert (dest / "notes.txt").read_text() == "edited since"
    assert (dest / "extra.txt").exists()
    assert not (dest / "a.jpg").exists()
    assert rep.conflicts


def test_undo_of_a_resumed_copy_removes_only_its_part(home):
    t = make(home, copy_max_files=2)
    run(t, src="~/Documents/Photos", dst="~/Documents/Backup")
    dest = home / "Documents/Backup/Photos"
    out2 = run(t, src="~/Documents/Photos", dst=str(dest), resume="yes")
    rep = UndoReport()
    _reverse(out2.undo, rep)
    assert len([p for p in dest.rglob("*") if p.is_file()]) == 2
