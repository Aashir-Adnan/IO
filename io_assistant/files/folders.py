"""Folder name -> path, deterministically (no model).

"my Documents folder", "the invoices folder", "Documents/Clients",
"the Clients folder in Work" are looked for by walking directories up to
``MAX_DEPTH`` levels below the places IO may look, instead of asking for a
full path. Case-insensitive; "my/the/folder/directory" ignored; plural vs
singular and spaces vs "_"/"-" tolerated. Hidden folders, dependency/cache
folders, excluded globs and IO's own checkout/data dir are never entered, and
the AccessGate vets every root.

Roots: the gate's allowlist roots, registered locations, and (``include_home``)
the user's home. Home is only for an explicit command to register a folder —
naming the folder IS the grant, the same as typing its path. Opening/listing
(implicit access) keeps to the gate unless home is itself allowed.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from rapidfuzz import fuzz
from sqlalchemy import select

from io_assistant.config import FilesConfig
from io_assistant.db import models as m
from io_assistant.files.paths import AccessDenied, AccessGate

__all__ = ["FolderResult", "find_folders", "parse_folder_phrase", "MAX_DEPTH"]

MAX_DEPTH = 3
_VISIT_CAP = 20000
_TIME_BUDGET_S = 2.0
# dependency / cache / build trees: never useful, often huge
SKIP_DIRS = {
    "node_modules", "venv", "virtualenv", "env", "__pycache__", "site-packages",
    "bower_components", "vendor", "target", "dist", "build", "cache", "caches",
    "appdata", "snap", "flatpak", "steamapps", "trash",
}
_STOP = {"the", "my", "a", "an", "folder", "folders", "directory", "directories",
         "dir", "called", "named", "files", "file", "all", "of"}
_IN = re.compile(r"\s+(?:in|under|inside|within)\s+(?:the\s+|my\s+)?", re.I)


@dataclass
class FolderResult:
    kind: Literal["one", "many", "none"]
    path: Path | None = None
    candidates: list[Path] = field(default_factory=list)
    suggestions: list[Path] = field(default_factory=list)   # closest, when none


def _sing(w: str) -> str:
    if len(w) > 3 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("ses"):
        return w[:-2]
    if len(w) > 2 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _norm(name: str) -> str:
    name = re.sub(r"['’]s?(?=\W|$)", "", name.lower())     # speech-to-text: "the client's folder"
    words = [w for w in re.split(r"[\s_\-.]+", name) if w and w not in _STOP]
    return " ".join(_sing(w) for w in words)


def parse_folder_phrase(phrase: str) -> list[str]:
    """Normalised path segments, outermost first."""
    p = (phrase or "").strip().strip("\"'").rstrip(".?!")
    p = re.sub(r"^~?/+", "", p)
    parts = _IN.split(p)
    segs: list[str] = []
    if len(parts) > 1:                      # "X folder in Y" -> Y / X
        for part in reversed(parts):
            segs += re.split(r"[/\\]+", part)
    else:
        segs = re.split(r"[/\\]+", p)
    out = [_norm(s) for s in segs]
    return [s for s in out if s]


def _roots(session, gate: AccessGate, home: Path | None, include_home: bool) -> list[Path]:
    roots: list[Path] = list(gate.roots)
    for (path,) in session.execute(
            select(m.FileNode.path).where(m.FileNode.registered_root)):
        p = Path(path)
        if p.is_dir():
            roots.append(p)
    if home is not None:
        allowed = include_home
        if not allowed:
            try:
                gate.assert_allowed(home, registered_keys=set())
                allowed = True
            except AccessDenied:
                pass
        if allowed and home.is_dir():
            roots.append(home)
    seen: dict[str, Path] = {}
    for r in roots:
        seen.setdefault(gate.key(r), r)
    return list(seen.values())


def _walk(root: Path, gate: AccessGate, config: FilesConfig, private: list[Path],
          out: dict[str, Path], budget: list) -> None:
    stack = [(root, 0)]
    while stack:
        d, depth = stack.pop()
        if depth >= MAX_DEPTH:
            continue
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            if budget[0] <= 0 or time.monotonic() > budget[1]:
                return
            budget[0] -= 1
            name = e.name
            if name.startswith(".") or name.lower() in SKIP_DIRS:
                continue
            try:
                if not e.is_dir(follow_symlinks=config.follow_symlinks):
                    continue
            except OSError:
                continue
            p = Path(e.path)
            if gate.is_excluded(p) or gate.is_excluded(p / "_"):
                continue
            if any(p == pv or pv in p.parents or p in pv.parents for pv in private):
                continue
            out.setdefault(gate.key(p), p)
            stack.append((p, depth + 1))


def _private_dirs(extra: list[Path] | None) -> list[Path]:
    from io_assistant.agent.fs import _io_private_dirs
    return [*(_io_private_dirs()), *(extra or [])]


def _seg_match(seg: str, name: str) -> int:
    """3 exact, 2 all words contained, 0 none."""
    n = _norm(name)
    if not n:
        return 0
    if n == seg:
        return 3
    words = seg.split()
    if all(w in n.split() or w in n for w in words):
        return 2
    return 0          # near-misses are offered as suggestions, never auto-picked


def _score(path: Path, segs: list[str]) -> int:
    """Worst segment tier along the path's tail; 0 if any ancestor segment misses."""
    parts = path.parts
    if len(parts) < len(segs):
        return 0
    tail = parts[-len(segs):]
    tiers = [_seg_match(s, t) for s, t in zip(segs, tail)]
    return 0 if 0 in tiers else min(tiers[-1], *tiers)


def find_folders(phrase: str, session, gate: AccessGate, config: FilesConfig, *,
                 home: Path | None = None, include_home: bool = False,
                 private: list[Path] | None = None) -> FolderResult:
    if not parse_folder_phrase(phrase):
        return FolderResult("none")
    return _find(phrase, session, gate, config, home=home, include_home=include_home,
                 private=private)


def _find(phrase: str, session, gate: AccessGate, config: FilesConfig, *,
          home: Path | None, include_home: bool, private: list[Path] | None) -> FolderResult:
    segs = parse_folder_phrase(phrase)
    home = (home or Path.home()).resolve()
    priv = _private_dirs(private)
    found: dict[str, Path] = {}
    budget = [_VISIT_CAP, time.monotonic() + _TIME_BUDGET_S]
    for root in _roots(session, gate, home, include_home):
        if any(root == pv or pv in root.parents for pv in priv):
            continue
        if not (root.name.startswith(".") or root.name.lower() in SKIP_DIRS):
            found.setdefault(gate.key(root), root)
        _walk(root, gate, config, priv, found, budget)
    for (path,) in session.execute(select(m.FileNode.path).where(m.FileNode.kind == "dir")):
        p = Path(path)
        if not any(x.startswith(".") for x in p.parts[1:]) and p.is_dir() \
                and not any(p == pv or pv in p.parents for pv in priv):
            found.setdefault(gate.key(p), p)

    scored = [(s, p) for p in found.values() if (s := _score(p, segs)) > 0]
    if scored:
        best = max(s for s, _ in scored)
        top = sorted((p for s, p in scored if s == best), key=lambda p: (len(p.parts), str(p)))
        # a folder nested in another match of the same name is the same intent
        if len(top) == 1:
            return FolderResult("one", path=top[0])
        return FolderResult("many", candidates=top[:6])
    last = segs[-1]
    close = sorted(((fuzz.ratio(last, _norm(p.name)), p) for p in found.values()),
                   key=lambda t: -t[0])
    sugg = [p for r, p in close if r >= 55][:3]
    return FolderResult("none", suggestions=sugg)
