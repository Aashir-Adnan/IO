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
- delete moves to the XDG trash, never unlinks; move never overwrites;
- copy never overwrites either (a taken name gets "name copy"), skips symlinks
  and credential files, stops at a per-call cap with a resume path, and is
  undone by removing exactly what it created;
- text is decided by content (files/textio.py); an edit keeps the file's own
  encoding, BOM and line endings, and returns a short unified diff.
"""
from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import os
import re
import shutil
import tempfile
import urllib.parse
from pathlib import Path
from typing import NamedTuple

from io_assistant import cancel
from io_assistant.agent.grants import grant_folder
from io_assistant.agent.tools import TOOLS_BY_NAME, ToolError, validate_args
from io_assistant.files.textio import TextInfo, decode_text, detect, encode_text

__all__ = ["WriteOutcome", "WriteMixin", "sha256_of"]

_NO_WRITE_SUFFIXES = {".pdf", ".docx", ".rtf", ".doc", ".odt", ".xlsx", ".pptx"}
_DIFF_LINES = 24
_NEW_FILE = TextInfo("utf-8", False, "lf")
_LINE_NO = re.compile(r"^\s*\d+\t", re.MULTILINE)


class WriteOutcome(NamedTuple):
    text: str                  # what the model is told
    undo: dict | None          # journal entry for undo; None = nothing changed
    diff: str = ""             # short unified diff, shown to the user


def sha256_of(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def human_size(n: int) -> str:
    x = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if x < 1024 or unit == "GB":
            return f"{int(x)} B" if unit == "B" else f"{x:.1f} {unit}"
        x /= 1024
    return f"{n} B"


def short_diff(old: str, new: str, name: str) -> str:
    lines = list(difflib.unified_diff(old.split("\n"), new.split("\n"), fromfile=name,
                                      tofile=name, n=1, lineterm=""))
    if len(lines) > _DIFF_LINES:
        lines = lines[:_DIFF_LINES] + [f"… {len(lines) - _DIFF_LINES} more diff lines"]
    return "\n".join(lines)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _split_name(name: str) -> tuple[str, str]:
    for dbl in (".tar.gz", ".tar.bz2", ".tar.xz"):
        if name.lower().endswith(dbl) and len(name) > len(dbl):
            return name[:-len(dbl)], name[-len(dbl):]
    stem, dot, ext = name.rpartition(".")
    return (name, "") if not dot or not stem else (stem, "." + ext)


def free_name(target: Path, is_dir: bool) -> Path:
    """`target`, or the first of 'name copy', 'name copy 2'… that doesn't exist."""
    if not os.path.lexists(target):
        return target
    stem, ext = (target.name, "") if is_dir else _split_name(target.name)
    n = 1
    while True:
        cand = target.with_name(f"{stem} copy{'' if n == 1 else f' {n}'}{ext}")
        if not os.path.lexists(cand):
            return cand
        n += 1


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


def _copy_atomic(src: Path, dst: Path) -> None:
    """copy2 in 1 MiB steps into a temp file beside `dst`, then rename: a Stop
    (checked between steps) or a failure leaves no partial destination."""
    tmp = dst.with_name(f".{dst.name}.io-part")
    try:
        with open(src, "rb") as fi, open(tmp, "wb") as fo:
            while block := fi.read(1 << 20):
                cancel.check()
                fo.write(block)
        shutil.copystat(src, tmp)
        os.replace(tmp, dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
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
        if name == "copy":
            return self._copy_grant_folders(a)
        raws = [a["src"], a["dst"]] if name == "move" else [a["path"]]
        for r in raws:
            self.check_write(self.resolve(r))        # a hard stop never reaches a grant ask
        return [grant_folder(self.resolve(r), self.reachable) for r in raws]

    def _copy_grant_folders(self, a: dict) -> list[Path]:
        self.resolve(a["src"])                 # reading the source may need access too
        if not a.get("dst"):
            return [grant_folder(self.resolve(a["src"]), self.reachable)]
        d = self.resolve(a["dst"])
        self.check_write(d)
        return [d] if d.is_dir() else [grant_folder(d, self.reachable)]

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
        self.check_write(fp)
        if fp.suffix.lower() in _NO_WRITE_SUFFIXES:
            raise ToolError(f"{fp}: IO can't edit {fp.suffix[1:]} files (they aren't plain "
                            "text). It can copy or move them; for the content, write a "
                            ".txt or .md file instead, or edit it in its own app.")
        if fp.is_dir():
            raise ToolError(f"{fp}: is a folder")

    def _load_text(self, fp: Path) -> tuple[str, TextInfo]:
        """The file as normalised text plus how to write it back."""
        if fp.stat().st_size > self._agent.edit_max_bytes:
            raise ToolError(f"{fp}: too big to edit here ({human_size(fp.stat().st_size)}). "
                            "Tell the user, and give them a command such as "
                            "`sed -i 's/old/new/' file` for a simple replacement.")
        raw = fp.read_bytes()
        info = detect(raw)
        if not info.is_text:
            raise ToolError(f"{fp}: a binary file (not text), so IO can't edit it.")
        return decode_text(raw, info), info

    def _is_root(self, p: Path) -> bool:
        return p in self._gate.roots or p == self.home

    # --- tools -----------------------------------------------------------
    def write_file(self, path: str, content: str) -> WriteOutcome:
        fp = self.resolve(path)
        self._text_target(fp)
        if not fp.parent.is_dir():
            raise ToolError(f"folder {fp.parent} does not exist; create it with make_dir first")
        if len(content.encode("utf-8")) > self._files.max_file_bytes:
            raise ToolError(f"content too large ({len(content)} chars)")
        if fp.exists():
            self._require_fresh(fp)
            old, info = self._load_text(fp)
            data = encode_text(content, info)
            pre = self._stash(fp)
            _atomic_write(fp, data)
            self._note_seen(fp)
            return WriteOutcome(f"replaced {fp} ({_lines(content)} lines, {len(data)} bytes)",
                                {"op": "overwrite", "path": str(fp), "pre": pre,
                                 "post": self._seen[str(fp)]},
                                short_diff(old, content, fp.name))
        data = encode_text(content, _NEW_FILE)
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
        text, info = self._load_text(fp)
        if info.newline == "mixed" and "\n" in old and old not in text:
            old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
        n = text.count(old)
        if n == 0:
            hint = ("do not include the line numbers read_file shows"
                    if _LINE_NO.search(old) else
                    "copy it exactly from read_file, without the line numbers")
            raise ToolError(f"'old' text not found in {fp}; {hint}")
        if n > 1:
            raise ToolError(f"'old' appears {n} times in {fp}; include more of the "
                            "surrounding text so it appears exactly once")
        updated = text.replace(old, new, 1)
        pre = self._stash(fp)
        _atomic_write(fp, encode_text(updated, info))
        self._note_seen(fp)
        return WriteOutcome(
            f"edited {fp}: replaced {_lines(old) or 1} line(s) with {_lines(new)} line(s)",
            {"op": "overwrite", "path": str(fp), "pre": pre, "post": self._seen[str(fp)]},
            short_diff(text, updated, fp.name))

    def make_dir(self, path: str) -> WriteOutcome:
        p = self.resolve(path)
        self.check_write(p)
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
        self.check_write(s)
        self.check_write(d)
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
        self.check_write(p)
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

    # --- copy ------------------------------------------------------------
    def _copy_plan(self, s: Path):
        """(dirs, files, links, protected) under folder `s`, relative, sorted.
        Symlinks are never followed; credential files and IO-private paths are
        left out."""
        dirs: list[str] = [""]
        files: list[tuple[str, int]] = []
        links = protected = 0
        for d, dnames, fnames in os.walk(s, followlinks=False):
            cancel.check()
            dp = Path(d)
            keep = []
            for n in sorted(dnames):
                c = dp / n
                if c.is_symlink():
                    links += 1
                elif self.hard_stop_reason(c.resolve()):
                    protected += 1
                else:
                    keep.append(n)
                    dirs.append(c.relative_to(s).as_posix())
            dnames[:] = keep
            for n in sorted(fnames):
                c = dp / n
                if c.is_symlink():
                    links += 1
                elif self.hard_stop_reason(c):
                    protected += 1
                else:
                    try:
                        files.append((c.relative_to(s).as_posix(), c.stat().st_size))
                    except OSError:
                        protected += 1
        return dirs, files, links, protected

    def copy(self, src: str, dst: str | None = None, resume: str | None = None) -> WriteOutcome:
        s = self.resolve(src)
        if not s.exists():
            raise ToolError(f"{s}: does not exist")
        resuming = str(resume or "").strip().lower() in ("yes", "true", "1", "y")
        is_dir = s.is_dir()
        note = ""
        if resuming:
            if not dst:
                raise ToolError("copy: resume needs dst = the folder the earlier copy made")
            target = self.resolve(dst)
            if not is_dir or not target.is_dir():
                raise ToolError(f"{target}: nothing to resume here; copy it normally")
        else:
            if not dst:
                want = s
            else:
                d = self.resolve(dst)
                want = d / s.name if d.is_dir() else d
                if not d.is_dir() and not d.parent.is_dir():
                    raise ToolError(f"folder {d.parent} does not exist; create it with "
                                    "make_dir first")
            target = free_name(want, is_dir)
            if target != want:
                note = (f" ({want.name} already existed there and IO never overwrites, "
                        f"so this copy is named {target.name})")
        self.check_write(target)
        if is_dir and (target == s or s in target.parents):
            raise ToolError(f"can't copy {s} into itself")
        if not resuming and self._is_root(target):
            raise ToolError(f"{target}: is an allowed root folder")
        if not is_dir:
            return self._copy_file(s, target, note)
        return self._copy_tree(s, target, note, resuming)

    def _copy_file(self, s: Path, target: Path, note: str) -> WriteOutcome:
        size = s.stat().st_size
        self._need_space(target.parent, size)
        _copy_atomic(s, target)
        st = target.stat()
        return WriteOutcome(
            f"copied {s.name} (1 file, {human_size(size)}) to {target}{note}",
            {"op": "copy", "root": str(target), "is_dir": False, "dirs": [],
             "files": [["", st.st_size, st.st_mtime_ns]]})

    def _need_space(self, where: Path, nbytes: int) -> None:
        try:
            free = shutil.disk_usage(where).free
        except OSError:
            return
        if nbytes + (1 << 20) > free:
            raise ToolError(f"not enough free space on that drive ({human_size(free)} free, "
                            f"{human_size(nbytes)} needed). Tell the user.")

    def _copy_tree(self, s: Path, target: Path, note: str, resuming: bool) -> WriteOutcome:
        dirs, files, links, protected = self._copy_plan(s)
        todo, already, clashes = [], 0, 0
        for rel, size in files:
            t = target / rel
            if os.path.lexists(t):
                try:
                    same = t.is_file() and t.stat().st_size == size
                except OSError:
                    same = False
                already, clashes = already + same, clashes + (not same)
            else:
                todo.append((rel, size))
        need = sum(sz for _r, sz in todo)
        if need > self._agent.copy_max_bytes:
            raise ToolError(f"{s}: too big for one copy ({human_size(need)}; the limit is "
                            f"{human_size(self._agent.copy_max_bytes)}). Copy its subfolders "
                            "one at a time, or tell the user to raise [agent] copy_max_bytes.")
        self._need_space(target if target.exists() else target.parent, need)
        batch = todo[:self._agent.copy_max_files]
        created_root = not target.exists()
        made_dirs: list[str] = []
        for rel in dirs:
            d = target / rel if rel else target
            if not d.exists():
                d.mkdir(parents=True)
                made_dirs.append(rel)
        done: list[list] = []
        copied_bytes = 0
        stopped = False
        for rel, size in batch:
            try:
                cancel.check()
                _copy_atomic(s / rel, target / rel)
            except cancel.TurnCancelled:
                stopped = True      # keep what is done (journalled, undoable); the loop ends the turn
                break
            st = (target / rel).stat()
            done.append([rel, st.st_size, st.st_mtime_ns])
            copied_bytes += st.st_size
        for rel in sorted(made_dirs, key=len, reverse=True):     # folder dates last
            try:
                shutil.copystat(s / rel if rel else s, target / rel if rel else target)
            except OSError:
                pass
        remaining = len(todo) - len(batch)
        journal = {"op": "copy", "root": str(target), "is_dir": True,
                   "created_root": created_root, "dirs": made_dirs, "files": done}
        extra = []
        if links:
            extra.append(f"{_plural(links, 'link')} skipped (IO doesn't follow shortcuts)")
        if protected:
            extra.append(f"{_plural(protected, 'protected item')} skipped (keys / private files)")
        if clashes:
            extra.append(f"{_plural(clashes, 'file')} already there and different, left alone")
        tail = f" Also: {'; '.join(extra)}." if extra else ""
        if stopped:
            return WriteOutcome(
                f"stopped: copied {len(done)} of {len(todo)} files ({human_size(copied_bytes)}) of "
                f"{s.name} to {target}{note}; the rest was not copied and no partial file "
                f"was left.", journal)
        if remaining > 0:
            total = len(batch) + remaining
            return WriteOutcome(
                f"copied {len(batch)} of {total} files ({human_size(copied_bytes)}) of "
                f"{s.name} to {target}{note}. Stopped at the per-call limit of "
                f"{self._agent.copy_max_files} files. To continue, call copy again with src="
                f"{s}, dst={target} and resume='yes' (files already copied are skipped).{tail}",
                journal)
        verb = "finished copying" if resuming else "copied"
        done_word = " Done." if resuming else ""
        return WriteOutcome(
            f"{verb} {s.name} ({_plural(len(done), 'file')}, {human_size(copied_bytes)}) "
            f"to {target}{note}.{done_word}{tail}", journal)
