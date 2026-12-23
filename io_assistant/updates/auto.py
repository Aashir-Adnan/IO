"""Fast-forward a git checkout to the update remote at launch, before the
window opens (`io run`). The only network call is the same `git fetch` as
updates/check.py (rules/local-first.md, case 7); `[updates] enabled = false`
or `auto_apply = false` opens no socket.

Safe by construction: it only ever `merge --ff-only`s `main` when the tree has
no tracked changes and no local commits. Never force, stash or reset --hard.
If anything after the merge fails (uv sync, migrations), `reset --keep` returns
to the recorded pre-update commit (uncommitted files are never touched) and the
old version starts.

Half-applied migration: `alembic upgrade head` runs the whole upgrade in ONE
transaction (env.py `context.begin_transaction()`; PostgreSQL DDL is
transactional), so a failing migration rolls back to the pre-update revision and
the previous commit still matches the database. A migration that succeeded is
only followed by this function returning; nothing after it can fail."""
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from io_assistant.config import Config
from io_assistant.updates.check import _git, find_repo

NOTICE = Path(".io-dev") / "update-notice.json"   # gitignored dev state dir
_MIGRATE = ("from io_assistant.config import load_config;"
            "from io_assistant.service.bootstrap import ensure_database;"
            "ensure_database(load_config())")


@dataclass
class AutoResult:
    # off | current | skipped | offline | updated | failed
    status: str
    old: str = ""
    new: str = ""
    subjects: list[str] = field(default_factory=list)
    message: str = ""


def _run(repo: Path, cmd: list[str], timeout: float) -> str | None:
    """None on success, else a short reason."""
    try:
        r = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, timeout=timeout)
    except Exception as e:  # noqa: BLE001 — missing binary, timeout
        return str(e) or type(e).__name__
    if r.returncode == 0:
        return None
    return ((r.stderr or r.stdout).strip().splitlines() or ["failed"])[-1]


def _write_notice(repo: Path, data: dict) -> None:
    p = repo / NOTICE
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(data))


def read_notice(repo: Path) -> dict | None:
    """The one-shot 'Updated to …' note: returned once, then removed."""
    p = repo / NOTICE
    try:
        data = json.loads(p.read_text())
        p.unlink()
        return data
    except (OSError, ValueError):
        return None


def auto_apply(repo: Path, remote: str = "origin", branch: str = "main", *,
               sync_cmd: list[str] | None = None, migrate_cmd: list[str] | None = None,
               timeout: float = 15.0) -> AutoResult:
    sync_cmd = sync_cmd or ["uv", "sync"]
    migrate_cmd = migrate_cmd or ["uv", "run", "python", "-c", _MIGRATE]
    g = lambda *a: _git(repo, *a, timeout=timeout)  # noqa: E731
    try:
        if g("rev-parse", "--abbrev-ref", "HEAD") != branch:
            return AutoResult("skipped")
        if g("status", "--porcelain", "--untracked-files=no"):
            return AutoResult("skipped")
        try:
            g("rev-parse", "--verify", "--quiet", "MERGE_HEAD")
            return AutoResult("skipped")   # a merge is in progress
        except RuntimeError:
            pass
        try:
            g("fetch", remote)
        except Exception:  # noqa: BLE001 — offline, bad remote, timeout
            return AutoResult("offline")
        target = f"{remote}/{branch}"
        g("rev-parse", "--verify", "--quiet", target)
        if int(g("rev-list", "--count", f"{target}..HEAD")) > 0:
            return AutoResult("skipped")   # local commits: the user decides
        if int(g("rev-list", "--count", f"HEAD..{target}")) == 0:
            return AutoResult("current")
        old = g("rev-parse", "HEAD")
        subjects = g("log", "--format=%s", "-n", "5", f"HEAD..{target}").splitlines()
    except Exception:  # noqa: BLE001 — odd repo state: leave it alone
        return AutoResult("skipped")

    def fail(step: str, why: str) -> AutoResult:
        try:
            if g("rev-parse", "HEAD") != old:
                g("reset", "--keep", old)
        except Exception:  # noqa: BLE001
            pass
        _run(repo, sync_cmd, 600)   # best effort: put the old dependencies back
        msg = f"Couldn't update IO ({step}). Running the previous version."
        _write_notice(repo, {"kind": "failed", "message": msg, "detail": why})
        return AutoResult("failed", old[:7], message=msg)

    try:
        g("merge", "--ff-only", target)
    except Exception as e:  # noqa: BLE001
        try:
            g("merge", "--abort")
        except Exception:  # noqa: BLE001 — nothing to abort for a refused ff
            pass
        return fail("merge", str(e))
    for step, cmd, t in (("dependencies", sync_cmd, 600), ("database", migrate_cmd, 300)):
        why = _run(repo, cmd, t)
        if why:
            return fail(step, why)
    new = g("rev-parse", "--short", "HEAD")
    _write_notice(repo, {"kind": "updated", "sha": new, "subjects": subjects})
    return AutoResult("updated", old[:7], new, subjects)


def run_at_launch(config: Config, **kw) -> AutoResult:
    """Guards from config and install type, then `auto_apply`. Never raises."""
    from io_assistant.updates import release as rel

    u = config.updates
    if (not u.enabled or not u.auto_apply or sys.platform == "win32"
            or rel.read_install(rel.install_root()) is not None):
        return AutoResult("off")
    repo = find_repo(config)
    if repo is None:
        return AutoResult("off")
    if u.branch not in ("", "main"):
        return AutoResult("skipped")
    try:
        return auto_apply(repo, u.remote, "main", **kw)
    except Exception as e:  # noqa: BLE001 — must never stop IO from starting
        return AutoResult("failed", message=str(e))
