import shutil
import subprocess
from pathlib import Path

import pytest

from io_assistant.config import UpdatesConfig
from io_assistant.updates.auto import auto_apply, read_notice, run_at_launch

GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(GIT is None, reason="git not installed")
OK, BAD = ["true"], ["false"]


def git(cwd, *args):
    return subprocess.run(
        [GIT, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
         *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo: Path, name: str, msg: str):
    (repo / name).write_text(msg)
    git(repo, "add", name)
    git(repo, "commit", "-m", msg)


@pytest.fixture
def repos(tmp_path):
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    work = tmp_path / "work"
    git(tmp_path, "clone", str(remote), str(work))
    commit(work, "a.txt", "first")
    git(work, "push", "-u", "origin", "main")
    other = tmp_path / "other"
    git(tmp_path, "clone", str(remote), str(other))
    return remote, work, other


def publish(other, name="b.txt", msg="add widgets"):
    commit(other, name, msg)
    git(other, "push", "origin", "main")


def head(repo):
    return git(repo, "rev-parse", "HEAD")


def apply(work, **kw):
    return auto_apply(work, sync_cmd=kw.pop("sync", OK), migrate_cmd=kw.pop("migrate", OK), **kw)


def test_fast_forwards_and_leaves_a_notice(repos):
    _, work, other = repos
    publish(other)
    old = head(work)
    r = apply(work)
    assert r.status == "updated" and r.old == old[:7] and r.new == head(work)[:7]
    assert r.subjects == ["add widgets"] and head(work) == head(other)
    n = read_notice(work)
    assert n["kind"] == "updated" and n["sha"] == r.new and n["subjects"] == ["add widgets"]
    assert read_notice(work) is None   # shown once


def test_up_to_date_is_silent(repos):
    _, work, _ = repos
    assert apply(work).status == "current" and read_notice(work) is None


def test_dirty_tree_is_left_alone(repos):
    _, work, other = repos
    publish(other)
    (work / "a.txt").write_text("my edit")
    old = head(work)
    assert apply(work).status == "skipped"
    assert head(work) == old and (work / "a.txt").read_text() == "my edit"
    assert read_notice(work) is None


def test_other_branch_is_left_alone(repos):
    _, work, other = repos
    git(work, "checkout", "-b", "feature")
    publish(other)
    old = head(work)
    assert apply(work).status == "skipped" and head(work) == old
    assert git(work, "rev-parse", "--abbrev-ref", "HEAD") == "feature"


def test_local_commits_ahead_are_left_alone(repos):
    _, work, other = repos
    commit(work, "mine.txt", "local work")
    publish(other)
    old = head(work)
    assert apply(work).status == "skipped" and head(work) == old


def test_offline_starts_old_version_silently(repos, tmp_path):
    remote, work, _ = repos
    shutil.rmtree(remote)
    old = head(work)
    r = apply(work)
    assert r.status == "offline" and head(work) == old and read_notice(work) is None


@pytest.mark.parametrize("which", ["sync", "migrate"])
def test_failed_step_rolls_back_and_says_so(repos, which):
    _, work, other = repos
    publish(other)
    old = head(work)
    r = apply(work, **{which: BAD})
    assert r.status == "failed" and head(work) == old
    assert (work / "a.txt").exists() and not (work / "b.txt").exists()
    n = read_notice(work)
    assert n["kind"] == "failed" and n["message"]


def test_failed_rollback_never_touches_uncommitted_files(repos):
    _, work, other = repos
    publish(other)
    (work / "untracked.txt").write_text("keep me")
    r = apply(work, sync=BAD)
    assert r.status == "failed" and (work / "untracked.txt").read_text() == "keep me"


def test_merge_refused_by_untracked_file_changes_nothing(repos):
    _, work, other = repos
    publish(other)
    (work / "b.txt").write_text("my own b")   # would be overwritten by the merge
    old = head(work)
    r = apply(work)
    assert r.status == "failed" and head(work) == old
    assert (work / "b.txt").read_text() == "my own b"


def test_config_off_switches_open_no_socket(repos, config):
    _, work, other = repos
    publish(other)
    for upd in ({"auto_apply": False}, {"enabled": False}):
        cfg = config.model_copy(update={"updates": UpdatesConfig(repo_dir=str(work), **upd)})
        assert run_at_launch(cfg, sync_cmd=OK, migrate_cmd=OK).status == "off"
    # no fetch happened: the remote-tracking ref still points at the old commit
    assert git(work, "rev-parse", "origin/main") != head(other)


def test_run_at_launch_applies_when_on(repos, config):
    _, work, other = repos
    publish(other)
    cfg = config.model_copy(update={"updates": UpdatesConfig(repo_dir=str(work))})
    assert cfg.updates.auto_apply is True
    assert run_at_launch(cfg, sync_cmd=OK, migrate_cmd=OK).status == "updated"
    assert head(work) == head(other)
