"""Worktree / commit / diff stat / merge — real git on throwaway repos."""
import subprocess

import pytest

from io_assistant.coding import gitops


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "proj"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.name", "Tester")
    _git(r, "config", "user.email", "t@example.invalid")
    (r / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "init")
    return r


def test_slug():
    assert gitops.slug("Fix the login bug in the header, please!") == "fix-the-login-bug-in"
    assert gitops.slug("!!!") == "work"


def test_worktree_on_new_branch_outside_checkout(repo, tmp_path):
    wt = gitops.create_worktree(repo, "fix-add", tmp_path / "wts")
    assert wt.branch == "io/fix-add"
    assert wt.path.parent == tmp_path / "wts" and (wt.path / "calc.py").exists()
    assert _git(repo, "branch", "--show-current") == "main"       # user's checkout untouched
    assert wt.base == _git(repo, "rev-parse", "HEAD")


def test_branch_name_is_made_unique(repo, tmp_path):
    a = gitops.create_worktree(repo, "x", tmp_path / "wts")
    b = gitops.create_worktree(repo, "x", tmp_path / "wts")
    assert a.branch == "io/x" and b.branch == "io/x-2" and a.path != b.path


def test_commit_and_diffstat(repo, tmp_path):
    wt = gitops.create_worktree(repo, "fix", tmp_path / "wts")
    assert gitops.commit_all(wt.path, "nothing") is None             # no changes
    (wt.path / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (wt.path / "new.py").write_text("x = 1\n")
    sha = gitops.commit_all(wt.path, "IO handoff: fix add")
    assert sha
    st = gitops.diff_stat(wt.path, wt.base)
    assert st.files == 2 and st.insertions == 2 and st.deletions == 1
    assert "calc.py" in st.text and "new.py" in st.text


def test_commit_without_identity_uses_io(tmp_path):
    r = tmp_path / "noid"
    r.mkdir()
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(tmp_path)}
    subprocess.run(["git", "init", "-q"], cwd=r, check=True, env=env)
    (r / "a").write_text("1")
    sha = gitops.commit_all(r, "first", env=env)
    assert sha
    assert "IO" in _git(r, "log", "-1", "--format=%an")


def test_merge_into_users_checkout(repo, tmp_path):
    wt = gitops.create_worktree(repo, "fix", tmp_path / "wts")
    (wt.path / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    gitops.commit_all(wt.path, "fix add")
    out = gitops.merge(repo, wt)
    assert out.ok, out.message
    assert "a + b" in (repo / "calc.py").read_text()
    assert not wt.path.exists()
    assert "io/fix" not in _git(repo, "branch")


def test_merge_refuses_dirty_checkout(repo, tmp_path):
    wt = gitops.create_worktree(repo, "fix", tmp_path / "wts")
    (wt.path / "calc.py").write_text("changed\n")
    gitops.commit_all(wt.path, "c")
    (repo / "calc.py").write_text("user's unsaved edit\n")
    out = gitops.merge(repo, wt)
    assert not out.ok and "uncommitted" in out.message
    assert (repo / "calc.py").read_text() == "user's unsaved edit\n"
    assert wt.path.exists()


def test_merge_conflict_aborts_cleanly(repo, tmp_path):
    wt = gitops.create_worktree(repo, "fix", tmp_path / "wts")
    (wt.path / "calc.py").write_text("theirs\n")
    gitops.commit_all(wt.path, "c")
    (repo / "calc.py").write_text("mine\n")
    _git(repo, "commit", "-qam", "mine")
    out = gitops.merge(repo, wt)
    assert not out.ok and "conflict" in out.message.lower()
    assert _git(repo, "status", "--porcelain") == ""
    assert (repo / "calc.py").read_text() == "mine\n"
    assert wt.path.exists()


def test_discard(repo, tmp_path):
    wt = gitops.create_worktree(repo, "fix", tmp_path / "wts")
    gitops.discard(repo, wt)
    assert not wt.path.exists() and "io/fix" not in _git(repo, "branch")
