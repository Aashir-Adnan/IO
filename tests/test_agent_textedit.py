"""Open and edit any text-like file: content-based detection, encodings and
line endings preserved, big files by range, a short diff of every change."""
from __future__ import annotations

import pytest

from io_assistant.agent.fs import FsTools
from io_assistant.agent.tools import ToolError
from io_assistant.config import AgentConfig, FilesConfig
from io_assistant.files.paths import AccessGate


@pytest.fixture
def home(tmp_path):
    (tmp_path / "w").mkdir()
    return tmp_path


def make(home, **agent):
    files = FilesConfig(allowlist_roots=[str(home / "w")])
    t = FsTools(AccessGate(files), files, AgentConfig(**agent), registered_keys=lambda: set(),
                home=home, undo_root=home / ".undo")
    t.begin_run("r1")
    return t


def edit(t, path, old, new):
    t.run("read_file", {"path": str(path)})
    return t.run("edit_file", {"path": str(path), "old": old, "new": new})


@pytest.mark.parametrize("name", ["Makefile", "notes", ".bashrc", "conf.d.local", "x.weird",
                                  "run.sh", "data.jsonl", ".env", "app.log", "s.yaml"])
def test_any_text_file_opens_and_edits_whatever_its_name(home, name):
    f = home / "w" / name
    f.write_text("alpha = 1\nbeta = 2\n")
    t = make(home)
    out = edit(t, f, "beta = 2", "beta = 3")
    assert f.read_text() == "alpha = 1\nbeta = 3\n"
    assert "-beta = 2" in out.diff and "+beta = 3" in out.diff


def test_binary_file_is_refused_by_content(home):
    f = home / "w" / "looks_like.txt"                 # a .txt that is really binary
    f.write_bytes(b"\x00\x01\x02\xff" * 500)
    with pytest.raises(ToolError, match="binary"):
        make(home).run("read_file", {"path": str(f)})


def test_text_hiding_under_a_binary_extension_is_text(home):
    f = home / "w" / "plain.bin"
    f.write_text("hello world\n")
    assert "hello world" in make(home).run("read_file", {"path": str(f)})


def test_crlf_file_keeps_its_line_endings(home):
    f = home / "w" / "win.txt"
    f.write_bytes(b"one\r\ntwo\r\nthree\r\n")
    edit(make(home), f, "two\nthree", "2\nthree")
    assert f.read_bytes() == b"one\r\n2\r\nthree\r\n"


def test_utf8_bom_is_kept(home):
    f = home / "w" / "bom.txt"
    f.write_bytes(b"\xef\xbb\xbfhello\n")
    edit(make(home), f, "hello", "bye")
    assert f.read_bytes() == b"\xef\xbb\xbfbye\n"


def test_utf16_file_stays_utf16(home):
    f = home / "w" / "u16.txt"
    f.write_bytes(b"\xff\xfe" + "alpha\r\nbeta\r\n".encode("utf-16-le"))
    edit(make(home), f, "beta", "gamma é")
    assert f.read_bytes() == b"\xff\xfe" + "alpha\r\ngamma é\r\n".encode("utf-16-le")


def test_latin1_file_stays_latin1(home):
    f = home / "w" / "old.txt"
    f.write_bytes(b"caf\xe9\nthe end\n")
    edit(make(home), f, "the end", "fin")
    assert f.read_bytes() == b"caf\xe9\nfin\n"


def test_mixed_line_endings_untouched_lines_are_byte_identical(home):
    f = home / "w" / "mixed.txt"
    f.write_bytes(b"a\r\nb\nc\r\nd\n")
    edit(make(home), f, "d", "D")
    assert f.read_bytes() == b"a\r\nb\nc\r\nD\n"


def test_write_file_overwrite_keeps_encoding_and_returns_a_diff(home):
    f = home / "w" / "win.txt"
    f.write_bytes(b"one\r\ntwo\r\n")
    t = make(home)
    t.run("read_file", {"path": str(f)})
    out = t.run("write_file", {"path": str(f), "content": "one\nTWO\n"})
    assert f.read_bytes() == b"one\r\nTWO\r\n"
    assert "-two" in out.diff and "+TWO" in out.diff


def test_new_files_are_utf8_lf(home):
    f = home / "w" / "new.md"
    make(home).run("write_file", {"path": str(f), "content": "héllo\nx\n"})
    assert f.read_bytes() == "héllo\nx\n".encode()


def test_diff_is_short(home):
    f = home / "w" / "long.txt"
    f.write_text("".join(f"line {i}\n" for i in range(500)))
    t = make(home)
    t.run("read_file", {"path": str(f)})
    out = t.run("write_file", {"path": str(f), "content": "".join(f"LINE {i}\n" for i in range(500))})
    assert out.diff.count("\n") < 40 and "more diff lines" in out.diff


def test_big_file_is_read_by_range_not_loaded(home):
    f = home / "w" / "big.log"
    with open(f, "w") as fh:
        for i in range(1, 60001):
            fh.write(f"entry {i:06d} " + "x" * 30 + "\n")
    t = make(home, read_max_bytes=10_000_000)
    t._files.max_file_bytes = 100_000                      # make it "big" for IO
    out = t.run("read_file", {"path": str(f), "offset": 50000, "limit": 3})
    assert "entry 050000" in out and "entry 050002" in out and "entry 050003" not in out
    assert "big file" in out


def test_big_file_can_still_be_edited_when_under_the_edit_cap(home):
    f = home / "w" / "big.log"
    f.write_text("".join(f"entry {i:06d}\n" for i in range(1, 20001)))
    t = make(home, edit_max_bytes=10_000_000)
    t._files.max_file_bytes = 10_000
    t.run("read_file", {"path": str(f), "offset": 19999, "limit": 2})
    t.run("edit_file", {"path": str(f), "old": "entry 019999\n", "new": "entry FIXED\n"})
    assert "entry FIXED" in f.read_text()


def test_absurd_files_are_refused_with_a_way_out(home):
    f = home / "w" / "huge.log"
    f.write_text("x\n" * 1000)
    t = make(home, read_max_bytes=100)
    with pytest.raises(ToolError, match="sed -n"):
        t.run("read_file", {"path": str(f)})
    t2 = make(home, edit_max_bytes=100)
    t2._files.max_file_bytes = 10_000_000
    t2.run("read_file", {"path": str(f)})
    with pytest.raises(ToolError, match="too big to edit"):
        t2.run("edit_file", {"path": str(f), "old": "x", "new": "y"})


def test_git_internals_are_never_edited(home):
    g = home / "w" / "repo" / ".git"
    g.mkdir(parents=True)
    (g / "config").write_text("[core]\n")
    t = make(home)
    t.run("read_file", {"path": str(g / "config")})        # looking is fine
    with pytest.raises(ToolError, match=r"\.git"):
        t.run("edit_file", {"path": str(g / "config"), "old": "core", "new": "x"})
    with pytest.raises(ToolError, match=r"\.git"):
        t.run("write_file", {"path": str(g / "new"), "content": "x"})


def test_grep_finds_text_in_odd_files(home):
    (home / "w" / "Makefile").write_text("build:\n\techo NEEDLE\n")
    (home / "w" / "blob.dat").write_bytes(b"\x00NEEDLE\x00" * 100)
    out = make(home).run("grep", {"pattern": "NEEDLE", "root": str(home / "w")})
    assert "Makefile" in out and "blob.dat" not in out
