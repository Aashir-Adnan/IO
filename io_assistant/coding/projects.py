"""Find the user's git project by name — a folder walk, never a model call.

Looks only under the folders IO may already read (`[files].allowlist_roots`
plus registered paths): a project is a directory holding `.git` (a folder, or
a file for a worktree/submodule), matched on its folder name with case,
spaces, `-`, `_` and `.` ignored. The walk doesn't descend into a repo,
hidden folders or dependency folders.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable

__all__ = ["find_repos", "norm_name"]

_SKIP = {"node_modules", "__pycache__", "venv", "site-packages", "dist", "build",
         "target", "vendor"}


def norm_name(name: str) -> str:
    return re.sub(r"[\s\-_.]+", "", (name or "").lower())


def _is_repo(p: Path) -> bool:
    return (p / ".git").exists()


def find_repos(name: str, roots: Iterable[Path], *, depth: int = 3,
               deny: Iterable[Path] = ()) -> list[Path]:
    want = norm_name(name)
    if not want:
        return []
    denied = {Path(d).resolve() for d in deny}
    found: set[Path] = set()

    def walk(d: Path, level: int):
        if d in denied:
            return
        if _is_repo(d):
            if norm_name(d.name) == want:
                found.add(d)
            return
        if level >= depth:
            return
        try:
            with os.scandir(d) as it:
                kids = [Path(e.path) for e in it
                        if e.is_dir(follow_symlinks=False)
                        and not e.name.startswith(".") and e.name not in _SKIP]
        except OSError:
            return
        for k in kids:
            walk(k, level + 1)

    for root in roots:
        r = Path(root).expanduser().resolve()
        if r.is_dir():
            walk(r, 0)
    return sorted(found)
