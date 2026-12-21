"""Project lookup is a deterministic folder walk: git repos under the roots IO
may already read, matched by folder name."""
from pathlib import Path

from io_assistant.coding.projects import find_repos


def _repo(p: Path, gitfile=False) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    if gitfile:
        (p / ".git").write_text("gitdir: /elsewhere\n")   # a worktree / submodule
    else:
        (p / ".git").mkdir()
    return p


def test_finds_by_folder_name_case_and_separator_insensitive(tmp_path):
    a = _repo(tmp_path / "code" / "Web-Shop")
    _repo(tmp_path / "code" / "blog")
    assert find_repos("webshop", [tmp_path]) == [a]
    assert find_repos("web_shop", [tmp_path]) == [a]
    assert find_repos("WEB SHOP", [tmp_path]) == [a]


def test_plain_folder_without_git_is_not_a_project(tmp_path):
    (tmp_path / "webshop").mkdir()
    assert find_repos("webshop", [tmp_path]) == []


def test_git_file_counts(tmp_path):
    a = _repo(tmp_path / "webshop", gitfile=True)
    assert find_repos("webshop", [tmp_path]) == [a]


def test_ambiguous_returns_all_sorted(tmp_path):
    a = _repo(tmp_path / "a" / "blog")
    b = _repo(tmp_path / "b" / "blog")
    assert find_repos("blog", [tmp_path]) == [a, b]


def test_depth_limit_and_skipped_dirs(tmp_path):
    _repo(tmp_path / "1" / "2" / "3" / "4" / "deep")
    _repo(tmp_path / "node_modules" / "blog")
    _repo(tmp_path / ".hidden" / "blog")
    assert find_repos("deep", [tmp_path], depth=3) == []
    assert find_repos("blog", [tmp_path]) == []
    assert find_repos("deep", [tmp_path], depth=5) != []


def test_root_itself_can_be_the_repo(tmp_path):
    r = _repo(tmp_path / "blog")
    assert find_repos("blog", [r]) == [r]


def test_denied_paths_never_match(tmp_path):
    r = _repo(tmp_path / "io")
    assert find_repos("io", [tmp_path], deny=[r]) == []


def test_overlapping_roots_dedupe(tmp_path):
    r = _repo(tmp_path / "x" / "blog")
    assert find_repos("blog", [tmp_path, tmp_path / "x"]) == [r]


def test_missing_root_is_skipped(tmp_path):
    assert find_repos("blog", [tmp_path / "nope"]) == []
