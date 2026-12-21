"""Agent write tools — mixed into FsTools. Deterministic Python.

Every path goes through `FsTools.resolve` (AccessGate + hard deny list), so a
write lands only where a read could. Authorization by the user (a per-run
folder grant) happens in the loop *before* these run; these enforce the file
rules themselves:

- read-before-write: an existing file is replaced or edited only if read_file
  saw it this run and it is unchanged since (sha256), as Claude Code does;
- edit_file replaces text that occurs exactly once;
- writes are atomic (temp file + rename) and never touch pdf/docx/rtf;
- every change returns an undo journal entry; overwritten bytes are stashed
  as a pre-image under the run's undo folder;
- delete moves to the XDG trash, never unlinks; move never overwrites.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
import shutil
import tempfile
import urllib.parse
from pathlib import Path
from typing import NamedTuple

from io_assistant.agent.grants import grant_folder
from io_assistant.agent.tools import TOOLS_BY_NAME, ToolError, validate_args

__all__ = ["WriteOutcome", "WriteMixin", "sha256_of"]

_NO_WRITE_SUFFIXES = {".pdf", ".docx", ".rtf", ".doc", ".odt", ".xlsx", ".pptx"}
_LINE_NO = re.compile(r"^\s*\d+\t", re.MULTILINE)


class WriteOutcome(NamedTuple):
    text: str                  # what the model is told
    undo: dict | None          # journal entry for undo; None = nothing changed


def sha256_of(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _lines(b: bytes | str) -> int:
    s = b.decode("utf-8", "replace") if isinstance(b, bytes) else b
    return len(s.splitlines())


def _atomic_write(fp: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=fp.parent, prefix=f".{fp.name}.", suffix=".io-tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if fp.exists():
            shutil.copymode(fp, tmp)
        os.replace(tmp, fp)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class WriteMixin:
    # set by FsTools.__init__: home, _gate, _files, _seen, _undo_root, _undo_dir

    # --- grants (asked by the loop before a write runs) --------------------
    def write_folders(self, name: str, args: dict) -> list[Path]:
        """The folders a write call needs a grant for. Raises ToolError for a
        bad call (the loop then lets the call run and report the error)."""
        a = validate_args(TOOLS_BY_NAME[name], args)
        if name == "make_dir" and self.resolve(a["path"]).is_dir():
            return []                        # a no-op: nothing to authorize
        raws = [a["src"], a["dst"]] if name == "move" else [a["path"]]
        return [grant_folder(self.resolve(r), self.reachable) for r in raws]

    # --- run bookkeeping -------------------------------------------------
    def begin_run(self, tag) -> None:
        self._undo_dir = self._undo_root / str(tag)
        self._stash_n = 0
        self._seen.clear()

    def _stash(self, fp: Path) -> str:
        self._undo_dir.mkdir(parents=True, exist_ok=True)
        self._stash_n += 1
        dst = self._undo_dir / f"{self._stash_n:04d}-{fp.name}.pre"
        shutil.copy2(fp, dst)
        return str(dst)

    def _note_seen(self, fp: Path) -> None:
        self._seen[str(fp)] = sha256_of(fp)

    def _require_fresh(self, fp: Path) -> None:
        h = self._seen.get(str(fp))
        if h is None:
            raise ToolError(f"{fp}: read it with read_file before changing it")
        if sha256_of(fp) != h:
            raise ToolError(f"{fp}: changed since you read it; read_file it again")

    def _text_target(self, fp: Path) -> None:
        if fp.suffix.lower() in _NO_WRITE_SUFFIXES:
            raise ToolError(f"{fp}: IO can't write {fp.suffix[1:]} files; "
                            "write a .txt or .md file instead")
        if fp.is_dir():
            raise ToolError(f"{fp}: is a folder")

    def _is_root(self, p: Path) -> bool:
        return p in self._gate.roots or p == self.home

    # --- tools -----------------------------------------------------------
    def write_file(self, path: str, content: str) -> WriteOutcome:
        fp = self.resolve(path)
        self._text_target(fp)
        if not fp.parent.is_dir():
            raise ToolError(f"folder {fp.parent} does not exist; create it with make_dir first")
        data = content.encode("utf-8")
        if len(data) > self._files.max_file_bytes:
            raise ToolError(f"content too large ({len(data)} bytes)")
        if fp.exists():
            self._require_fresh(fp)
            pre = self._stash(fp)
            _atomic_write(fp, data)
            self._note_seen(fp)
            return WriteOutcome(f"replaced {fp} ({_lines(data)} lines, {len(data)} bytes)",
                                {"op": "overwrite", "path": str(fp), "pre": pre,
                                 "post": self._seen[str(fp)]})
        _atomic_write(fp, data)
        self._note_seen(fp)
        return WriteOutcome(f"wrote {fp} (new file, {_lines(data)} lines, {len(data)} bytes)",
                            {"op": "create", "path": str(fp), "post": self._seen[str(fp)]})

    def edit_file(self, path: str, old: str, new: str) -> WriteOutcome:
        fp = self.resolve(path)
        self._text_target(fp)
        if not fp.is_file():
            raise ToolError(f"{fp}: does not exist")
        self._require_fresh(fp)
        raw = fp.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ToolError(f"{fp}: not a UTF-8 text file") from None
        n = text.count(old)
        if n == 0:
            hint = ("do not include the line numbers read_file shows"
                    if _LINE_NO.search(old) else
                    "copy it exactly from read_file, without the line numbers")
            raise ToolError(f"'old' text not found in {fp}; {hint}")
        if n > 1:
            raise ToolError(f"'old' appears {n} times in {fp}; include more of the "
                            "surrounding text so it appears exactly once")
        pre = self._stash(fp)
        _atomic_write(fp, text.replace(old, new, 1).encode("utf-8"))
        self._note_seen(fp)
        return WriteOutcome(
            f"edited {fp}: replaced {_lines(old) or 1} line(s) with {_lines(new)} line(s)",
            {"op": "overwrite", "path": str(fp), "pre": pre, "post": self._seen[str(fp)]})

    def make_dir(self, path: str) -> WriteOutcome:
        p = self.resolve(path)
        if p.exists():
            if p.is_dir():
                return WriteOutcome(f"{p} already exists", None)
            raise ToolError(f"{p}: a file with that name exists")
        top = p
        while not top.parent.exists():
            top = top.parent
        p.mkdir(parents=True)
        return WriteOutcome(f"created folder {p}", {"op": "mkdir", "path": str(top)})

    def move(self, src: str, dst: str) -> WriteOutcome:
        s, d = self.resolve(src), self.resolve(dst)
        if not s.exists():
            raise ToolError(f"{s}: does not exist")
        if self._is_root(s):
            raise ToolError(f"{s}: is an allowed root folder; IO won't move it")
        if d.exists():
            raise ToolError(f"{d}: already exists; IO never overwrites with move")
        if d == s or s in d.parents:
            raise ToolError(f"can't move {s} into itself")
        if not d.parent.is_dir():
            raise ToolError(f"folder {d.parent} does not exist; create it with make_dir first")
        shutil.move(str(s), str(d))
        if str(s) in self._seen:
            self._seen[str(d)] = self._seen.pop(str(s))
        return WriteOutcome(f"moved {s} -> {d}", {"op": "move", "src": str(s), "dst": str(d)})

    def delete(self, path: str) -> WriteOutcome:
        p = self.resolve(path)
        if not p.exists():
            raise ToolError(f"{p}: does not exist")
        if self._is_root(p):
            raise ToolError(f"{p}: is an allowed root folder; IO won't delete it")
        if os.name == "nt":
            raise ToolError("delete is not available on Windows yet")
        trash = self.home / ".local" / "share" / "Trash"
        (trash / "files").mkdir(parents=True, exist_ok=True)
        (trash / "info").mkdir(parents=True, exist_ok=True)
        name, n = p.name, 1
        while (trash / "files" / name).exists() or (trash / "info" / f"{name}.trashinfo").exists():
            n += 1
            name = (f"{p.stem}.{n}{p.suffix}" if p.is_file() else f"{p.name}.{n}")
        info = trash / "info" / f"{name}.trashinfo"
        info.write_text("[Trash Info]\n"
                        f"Path={urllib.parse.quote(str(p), safe='/')}\n"
                        f"DeletionDate={dt.datetime.now().strftime('%Y-%m-%dT%H:%M:%S')}\n")
        trashed = trash / "files" / name
        shutil.move(str(p), str(trashed))
        self._seen.pop(str(p), None)
        return WriteOutcome(f"moved {p} to the trash",
                            {"op": "trash", "path": str(p), "trashed": str(trashed),
                             "info": str(info)})
