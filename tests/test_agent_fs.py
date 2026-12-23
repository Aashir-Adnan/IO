"""Agent read tools: deterministic, AccessGate-bounded, capped output."""
from __future__ import annotations

from pathlib import Path

import pytest

from io_assistant.agent.fs import FsTools, ToolError
from io_assistant.agent.tools import READ_TOOLS, ToolArgError, validate_args
from io_assistant.config import AgentConfig, FilesConfig
from io_assistant.files.paths import AccessGate


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "Documents"
    (root / "notes").mkdir(parents=True)
    (root / "notes" / "lease.md").write_text("Rent is $1200.\nRenewal date: 2027-03-01\n")
    (root / "notes" / "todo.txt").write_text("buy milk\ncall mom\n")
    (root / "big.txt").write_text("".join(f"line {i}\n" for i in range(1, 1001)))
    (root / "server.pem").write_text("SECRET=1\n")
    (root / ".env").write_text("TOKEN=abc\n")
    (tmp_path / "outside.txt").write_text("not allowed\n")
    return tmp_path


def _tools(tree, **agent_kw):
    files = FilesConfig(allowlist_roots=[str(tree / "Documents")])
    return FsTools(AccessGate(files), files, AgentConfig(**agent_kw),
                   registered_keys=lambda: set(), home=tree)


def test_list_dir_shows_children_and_hides_excluded(tree):
    out = _tools(tree).list_dir(path=str(tree / "Documents"))
    assert "notes/" in out and "big.txt" in out
    assert "server.pem" not in out          # credential files stay hidden
    assert ".env" in out                     # an env file is an ordinary file


def test_list_dir_depth_two_shows_grandchildren(tree):
    out = _tools(tree).list_dir(path=str(tree / "Documents"), depth=2)
    assert "notes/lease.md" in out


def test_tilde_expands_to_the_real_home(tree):
    out = _tools(tree).list_dir(path="~/Documents")
    assert "notes/" in out


def test_relative_paths_resolve_against_home(tree):
    assert "lease.md" in _tools(tree).list_dir(path="Documents/notes")


def test_outside_the_roots_is_refused_and_names_the_roots(tree):
    with pytest.raises(ToolError) as e:
        _tools(tree).read_file(path=str(tree / "outside.txt"))
    assert "Documents" in str(e.value)        # tells the model where it may look


def test_dotdot_escape_is_refused(tree):
    with pytest.raises(ToolError):
        _tools(tree).read_file(path=str(tree / "Documents" / ".." / "outside.txt"))


def test_symlink_escape_is_refused(tree):
    link = tree / "Documents" / "sneaky.txt"
    link.symlink_to(tree / "outside.txt")
    with pytest.raises(ToolError):
        _tools(tree).read_file(path=str(link))


def test_env_files_are_readable(tree):
    assert "TOKEN=abc" in _tools(tree).read_file(path=str(tree / "Documents" / ".env"))


def test_excluded_file_is_refused(tree):
    with pytest.raises(ToolError):
        _tools(tree).read_file(path=str(tree / "Documents" / "server.pem"))


def test_ios_own_checkout_is_never_readable(tmp_path):
    import io_assistant
    checkout = Path(io_assistant.__file__).resolve().parents[1]
    files = FilesConfig(allowlist_roots=[str(checkout.parent)])
    t = FsTools(AccessGate(files), files, AgentConfig(),
                registered_keys=lambda: set(), home=tmp_path)
    with pytest.raises(ToolError):
        t.read_file(path=str(checkout / "config.toml"))


def test_read_file_numbers_lines(tree):
    out = _tools(tree).read_file(path=str(tree / "Documents" / "notes" / "lease.md"))
    assert "1\tRent is $1200." in out and "2\tRenewal date" in out


def test_read_file_pages_with_offset_and_limit(tree):
    out = _tools(tree).read_file(path=str(tree / "Documents" / "big.txt"),
                                 offset=500, limit=3)
    assert "500\tline 500" in out and "502\tline 502" in out
    assert "503\t" not in out
    assert "1000 lines" in out                 # says there is more


def test_read_file_caps_lines_at_the_configured_limit(tree):
    out = _tools(tree, read_line_limit=10).read_file(
        path=str(tree / "Documents" / "big.txt"), limit=5000)
    assert "10\tline 10" in out and "11\t" not in out


def test_read_file_on_a_directory_is_an_error(tree):
    with pytest.raises(ToolError):
        _tools(tree).read_file(path=str(tree / "Documents"))


def test_grep_finds_matches_with_line_numbers(tree):
    out = _tools(tree).grep(pattern="(?i)renewal", root=str(tree / "Documents"))
    assert "notes/lease.md:2:" in out
    assert "todo.txt" not in out


def test_grep_bad_regex_is_a_tool_error(tree):
    with pytest.raises(ToolError):
        _tools(tree).grep(pattern="([", root=str(tree / "Documents"))


def test_grep_never_searches_excluded_files(tree):
    assert "SECRET" not in _tools(tree).grep(pattern="SECRET", root=str(tree / "Documents"))


def test_grep_caps_matches(tree):
    out = _tools(tree, max_matches=5).grep(pattern="line", root=str(tree / "Documents"))
    assert out.count("big.txt:") == 5 and "more" in out


def test_glob_matches_under_root(tree):
    out = _tools(tree).glob(pattern="**/*.md", root=str(tree / "Documents"))
    assert "notes/lease.md" in out and "todo.txt" not in out


def test_stat_reports_kind_and_size(tree):
    out = _tools(tree).stat(path=str(tree / "Documents" / "notes" / "todo.txt"))
    assert "file" in out and "18 bytes" in out


def test_run_dispatches_by_name_and_validates(tree):
    t = _tools(tree)
    assert "lease.md" in t.run("list_dir", {"path": str(tree / "Documents" / "notes")})
    with pytest.raises(ToolArgError):
        t.run("list_dir", {})
    with pytest.raises(ToolError):
        t.run("rm_rf", {"path": "/"})


def test_validate_args_coerces_integers_and_drops_unknown_keys():
    spec = next(s for s in READ_TOOLS if s.name == "read_file")
    assert validate_args(spec, {"path": "a", "offset": "3", "bogus": 1}) == \
        {"path": "a", "offset": 3}
    with pytest.raises(ToolArgError):
        validate_args(spec, {"path": "a", "offset": "three"})


def test_every_read_tool_is_kind_read():
    assert {s.kind for s in READ_TOOLS} == {"read"}
    assert {s.name for s in READ_TOOLS} == {"list_dir", "glob", "grep", "read_file", "stat"}


def test_glob_double_star_matches_files_directly_under_root(tree):
    # '**/' means zero or more folders, as in pathlib — not "at least one"
    out = _tools(tree).glob(pattern="**/*.md", root=str(tree / "Documents" / "notes"))
    assert "lease.md" in out


def test_glob_middle_double_star_matches_zero_folders(tree):
    out = _tools(tree).glob(pattern="notes/**/*.txt", root=str(tree / "Documents"))
    assert "notes/todo.txt" in out


def test_glob_single_star_does_not_cross_folders(tree):
    out = _tools(tree).glob(pattern="*.md", root=str(tree / "Documents"))
    assert "notes/lease.md" not in out


@pytest.mark.parametrize("g", ["*.md", "**/*.md", "notes/*.md"])
def test_grep_glob_filter_accepts_name_or_path_patterns(tree, g):
    out = _tools(tree).grep(pattern="Rent", root=str(tree / "Documents"), glob=g)
    assert "notes/lease.md:1:" in out


def test_grep_with_an_empty_filtered_result_shows_matches_in_other_files(tree):
    # small models guess the wrong extension ("notes are .txt") and stop at
    # "(no matches)"; say so and show what the unfiltered search finds
    out = _tools(tree).grep(pattern="Renewal", root=str(tree / "Documents"), glob="*.txt")
    assert "no matches in files matching '*.txt'" in out
    assert "notes/lease.md:2:" in out


def test_grep_filtered_with_no_matches_anywhere_says_so_plainly(tree):
    out = _tools(tree).grep(pattern="zebra", root=str(tree / "Documents"), glob="*.txt")
    assert out.endswith("(no matches in any file)")
