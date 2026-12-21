"""Per-run write grants. Pure bookkeeping, no I/O beyond `exists()`.

A grant is a folder the user approved writes in *for this run*; it covers the
folder and everything below it. The folder is chosen in Python, never by the
model: the target's nearest existing parent, as long as that parent is itself
within reach — otherwise just the target.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterable

__all__ = ["TaskGrants", "grant_folder"]


def grant_folder(target: Path, reachable: Callable[[Path], bool]) -> Path:
    folder = target.parent
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    return folder if reachable(folder) else target


class TaskGrants:
    def __init__(self, folders: Iterable[Path] = ()):
        self._folders: list[Path] = []
        for f in folders:
            self.add(f)

    def add(self, folder: Path) -> None:
        folder = Path(folder)
        if not self.covers(folder):
            self._folders = [f for f in self._folders if folder not in f.parents]
            self._folders.append(folder)

    def covers(self, path: Path) -> bool:
        path = Path(path)
        return any(path == f or f in path.parents for f in self._folders)

    def as_list(self) -> list[str]:
        return [str(f) for f in self._folders]
