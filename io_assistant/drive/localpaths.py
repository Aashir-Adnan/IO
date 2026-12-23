"""Local file/folder phrases -> real paths for Drive turns, deterministically.

The user NAMING a path or folder in a command that they then confirm (upload) or
that only writes into a folder they named (download) is the grant, the same as
`files/folders.py` treats "register this folder". Secrets and IO's own files are
never reachable either way."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import func, select

from io_assistant.agent.fs import _HARD_DENY_HOME, _io_private_dirs
from io_assistant.config import FilesConfig
from io_assistant.db import models as m
from io_assistant.files.folders import find_folders
from io_assistant.files.paths import AccessGate

_PATHY = re.compile(r"^(?:~|/|[A-Za-z]:[\\/]|\.{1,2}/)|[\\/]")
_WORDS = re.compile(r"^(?:the|my|this|that)\s+", re.I)
_TAIL = re.compile(r"\s+(?:folder|directory|dir|file)$", re.I)
_COMMON = ("Downloads", "Documents", "Desktop", "Pictures")


@dataclass
class Resolved:
    path: Path | None = None
    problem: str = ""
    options: list[Path] = field(default_factory=list)


class LocalPaths:
    def __init__(self, session, gate: AccessGate, files: FilesConfig, home: Path | None = None):
        self._s, self._gate, self._files = session, gate, files
        self.home = (home or Path.home()).resolve()
        self._private = _io_private_dirs() + [self.home / d for d in _HARD_DENY_HOME]

    def is_private(self, p: Path) -> bool:
        p = p.resolve(strict=False)
        return any(p == pv or pv in p.parents for pv in self._private)

    def _expand(self, raw: str) -> Path:
        raw = raw.strip()
        if raw == "~" or raw.startswith(("~/", "~\\")):
            return (self.home / raw[2:]).resolve(strict=False) if len(raw) > 1 else self.home
        p = Path(raw)
        return (p if p.is_absolute() else self.home / p).resolve(strict=False)

    @staticmethod
    def _clean(phrase: str) -> tuple[str, bool]:
        """(phrase without filler words, said "folder")"""
        s = (phrase or "").strip().strip("\"'").rstrip(".?!")
        s = _WORDS.sub("", s)
        folder = bool(re.search(r"\b(?:folder|directory)$", s, re.I))
        return _TAIL.sub("", s).strip(), folder

    def _vet(self, p: Path) -> Resolved:
        if self.is_private(p):
            return Resolved(problem=f"{p.name}: that's off-limits (secrets or IO's own files).")
        return Resolved(path=p)

    # --- what to upload -------------------------------------------------------
    def source(self, phrase: str) -> Resolved:
        s, said_folder = self._clean(phrase)
        if not s:
            return Resolved(problem="Which file or folder should I upload?")
        if _PATHY.search(s):
            p = self._expand(s)
            if p.exists():
                return self._vet(p)
            return Resolved(problem=f"I couldn't find {s}.")
        if said_folder or "." not in s:
            r = find_folders(s, self._s, self._gate, self._files, home=self.home, include_home=True,
                             private=self._private)
            if r.kind == "one":
                return self._vet(r.path)
            if r.kind == "many":
                return Resolved(problem=f"More than one folder matches \"{s}\":", options=r.candidates)
            if said_folder:
                return Resolved(problem=f"I couldn't find a folder called \"{s}\"."
                                        + (f" Closest: {', '.join(str(x) for x in r.suggestions)}." if r.suggestions else ""))
        hits = self._find_file(s)
        if len(hits) == 1:
            return self._vet(hits[0])
        if hits:
            return Resolved(problem=f"More than one file matches \"{s}\":", options=hits[:6])
        return Resolved(problem=f"I couldn't find a file called \"{s}\". Give me its path, e.g. ~/Documents/{s}.")

    def _find_file(self, name: str) -> list[Path]:
        low = name.casefold()
        found: dict[str, Path] = {}
        rows = self._s.execute(select(m.FileNode.path).where(
            m.FileNode.kind == "file", func.lower(m.FileNode.path).like(f"%{low.replace('%', '')}%"))
            .limit(50)).scalars()
        for raw in rows:
            p = Path(raw)
            if p.is_file() and not self.is_private(p) and p.name.casefold() == low:
                found[str(p)] = p
        if not found:
            for d in _COMMON:                       # a shallow look in the usual places
                base = self.home / d
                if not base.is_dir():
                    continue
                for root, dirs, files in os.walk(base):
                    dirs[:] = [x for x in dirs if not x.startswith(".")]
                    if Path(root).relative_to(base).parts.__len__() >= 2:
                        dirs[:] = []
                    for f in files:
                        if f.casefold() == low:
                            p = Path(root) / f
                            if not self.is_private(p):
                                found[str(p)] = p
        return sorted(found.values(), key=str)

    # --- where to put a download ------------------------------------------------
    def folder(self, phrase: str) -> Resolved:
        s, _ = self._clean(phrase)
        if not s:
            return Resolved(problem="Which folder?")
        if _PATHY.search(s):
            p = self._expand(s)
            if p.is_dir():
                return self._vet(p)
            return Resolved(problem=f"{s} isn't a folder I can find.")
        r = find_folders(s, self._s, self._gate, self._files, home=self.home, include_home=True,
                         private=self._private)
        if r.kind == "one":
            return self._vet(r.path)
        if r.kind == "many":
            return Resolved(problem=f"More than one folder matches \"{s}\":", options=r.candidates)
        return Resolved(problem=f"I couldn't find a folder called \"{s}\".")
