"""Git for handoffs: a worktree on a new `io/<slug>` branch outside the user's
checkout, IO's commit of the result, diff stat, and the merge the user asks
for. Plain git subprocesses; nothing here ever pushes.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

__all__ = ["Worktree", "DiffStat", "MergeOutcome", "slug", "create_worktree",
           "commit_all", "diff_stat", "merge", "discard"]

_IO_IDENT = ["-c", "user.name=IO (Claude Code handoff)", "-c", "user.email=io@localhost"]


@dataclass
class Worktree:
    repo: Path
    path: Path
    branch: str
    base: str


@dataclass
class DiffStat:
    files: int
    insertions: int
    deletions: int
    text: str


@dataclass
class MergeOutcome:
    ok: bool
    message: str


class GitError(RuntimeError):
    pass


def _git(cwd, *args, env: Mapping[str, str] | None = None, check=True) -> str:
    full_env = None
    if env is not None:
        full_env = {**os.environ, **env}
    full_env = {**(full_env or os.environ), "GIT_TERMINAL_PROMPT": "0"}
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=full_env)
    if check and p.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {p.stderr.strip() or p.stdout.strip()}")
    return p.stdout.strip()


def _ok(cwd, *args) -> bool:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True).returncode == 0


def slug(work: str, words: int = 5) -> str:
    parts = re.findall(r"[a-z0-9]+", (work or "").lower())[:words]
    return "-".join(parts) or "work"


def create_worktree(repo: Path, name: str, root: Path) -> Worktree:
    repo = Path(repo)
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    base = _git(repo, "rev-parse", "HEAD")
    branch, n = f"io/{name}", 1
    while _ok(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}") \
            or (root / f"{repo.name}-{branch[3:]}").exists():
        n += 1
        branch = f"io/{name}-{n}"
    path = root / f"{repo.name}-{branch[3:]}"
    _git(repo, "worktree", "add", "-q", "-b", branch, str(path), base)
    return Worktree(repo=repo, path=path, branch=branch, base=base)


def _has_identity(cwd, env) -> bool:
    return bool(_git(cwd, "config", "user.email", env=env, check=False))


def commit_all(path: Path, message: str, *, env: Mapping[str, str] | None = None) -> str | None:
    """Stage and commit everything in the worktree. None when nothing changed."""
    _git(path, "add", "-A", env=env)
    if not _git(path, "status", "--porcelain", env=env):
        return None
    ident = [] if _has_identity(path, env) else _IO_IDENT
    _git(path, *ident, "commit", "-q", "--no-verify", "-m", message, env=env)
    return _git(path, "rev-parse", "HEAD", env=env)


def diff_stat(path: Path, base: str) -> DiffStat:
    text = _git(path, "diff", "--stat", f"{base}..HEAD")
    short = _git(path, "diff", "--shortstat", f"{base}..HEAD")
    nums = {k: int(v) for v, k in re.findall(r"(\d+) (file|insertion|deletion)", short)}
    return DiffStat(nums.get("file", 0), nums.get("insertion", 0), nums.get("deletion", 0), text)


def merge(repo: Path, wt: Worktree) -> MergeOutcome:
    """Merge the handoff branch into whatever the user's checkout has checked
    out. Refuses on uncommitted tracked changes; aborts cleanly on conflict.
    On success the worktree and branch are removed. Never pushes."""
    repo = Path(repo)
    if _git(repo, "status", "--porcelain", "--untracked-files=no"):
        return MergeOutcome(False, f"{repo.name} has uncommitted changes — commit or "
                                   "stash them first, then ask again.")
    current = _git(repo, "branch", "--show-current") or "HEAD"
    p = subprocess.run(["git", "merge", "--no-ff", "--no-edit", wt.branch], cwd=repo,
                       capture_output=True, text=True,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": "true"})
    if p.returncode != 0:
        _git(repo, "merge", "--abort", check=False)
        conflict = "CONFLICT" in p.stdout or "conflict" in p.stderr.lower()
        why = ("it has a merge conflict with your changes" if conflict
               else p.stderr.strip()[:200] or "git refused")
        return MergeOutcome(False, f"Couldn't merge {wt.branch} into {current}: {why}. "
                                   "Nothing was changed; the branch is still there.")
    discard(repo, wt)
    return MergeOutcome(True, f"Merged {wt.branch} into {current} in {repo.name}. "
                              "Not pushed.")


def discard(repo: Path, wt: Worktree) -> None:
    _git(repo, "worktree", "remove", "--force", str(wt.path), check=False)
    _git(repo, "worktree", "prune", check=False)
    _git(repo, "branch", "-D", wt.branch, check=False)
