"""Agent file tools. Deterministic Python; every path passes the AccessGate.
Read tools live here; write tools are mixed in from `write.py`.

Paths from the model are normalised here, not trusted: `~` expands to the real
home, relative paths resolve against home, and `..` / symlinks are resolved
before the gate sees them — so an escape lands outside the roots and is refused.
IO's own checkout and data dir, the undo stash, the trash, browser profiles,
keyrings, private keys and the OS's own folders are HARD stops, whatever the
roots say. Every other path outside the roots is SOFT: `NeedAccess` carries the
folder to ask the user about, the loop pauses for a one-click "Allow", and the
original call then runs.
"""
from __future__ import annotations

import datetime as dt
import fnmatch
import io
import os
import re
from pathlib import Path
from typing import Callable

import io_assistant
from io_assistant import cancel
from io_assistant.agent.tools import TOOLS_BY_NAME, ToolError, validate_args
from io_assistant.agent.write import WriteMixin, WriteOutcome
from io_assistant.config import AgentConfig, FilesConfig
from io_assistant.files.paths import AccessDenied, AccessGate
from io_assistant.files.textio import decode_text, detect

__all__ = ["FsTools", "ToolError", "WriteOutcome", "NeedAccess", "HardStop"]

# Hard stops. Under home: secrets and app state the agent never reads or writes.
_HARD_DENY_HOME = (
    ".mozilla", ".config/google-chrome", ".config/chromium", ".config/BraveSoftware",
    ".config/microsoft-edge", ".config/vivaldi", ".var/app/org.mozilla.firefox",
    "snap/firefox/common/.mozilla", "Library/Application Support/Google/Chrome",
    "Library/Application Support/Firefox", "Library/Keychains",
    ".local/share/keyrings", ".password-store", ".local/share/Trash",
    ".ssh", ".gnupg", ".aws", ".config/io")
_SYSTEM_POSIX = ("/etc", "/usr", "/boot", "/sys", "/proc", "/dev", "/bin", "/sbin",
                 "/lib", "/lib32", "/lib64", "/run", "/var/lib", "/System", "/private/etc")
_SYSTEM_ENV = ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")

# exclude-glob classes: noise is hidden from listings; env files are normal files
# the user may ask to edit; anything else (keys, keepass, user-added) is a hard stop
_NOISE = ("node_modules", "__pycache__", ".venv", ".git")
_SOFT_ENV = (".env",)

_DOC_SUFFIXES = {".pdf", ".docx", ".rtf"}
_LINE_CHARS = 200
_LIST_CAP = 300
_LONG_LINE = 2000


class HardStop(ToolError):
    """A place IO never works in, whatever the user says. The text says why and
    that the user can do it themselves."""


class NeedAccess(ToolError):
    """The path is outside the places IO may work, but nothing forbids it: the
    user can allow `folder` with one click and the call is retried."""

    def __init__(self, path: Path, folder: Path, roots: str):
        self.path, self.folder = path, folder
        super().__init__(f"{path}: access denied — outside the places IO may work "
                         f"({roots}). The user can allow IO to work in {folder}; "
                         "IO is asking them now.")


def glob_regex(pattern: str) -> re.Pattern:
    """pathlib-style glob over '/'-separated relative paths: '**/' is zero or
    more folders, '*' and '?' never cross a '/'."""
    i, out = 0, []
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?"); i += 3
        elif pattern.startswith("**", i):
            out.append(".*"); i += 2
        elif pattern[i] == "*":
            out.append("[^/]*"); i += 1
        elif pattern[i] == "?":
            out.append("[^/]"); i += 1
        else:
            out.append(re.escape(pattern[i])); i += 1
    return re.compile("".join(out) + r"\Z", re.IGNORECASE if os.name == "nt" else 0)


def _io_private_dirs() -> list[Path]:
    pkg = Path(io_assistant.__file__).resolve().parent
    out = [Path("~/.local/share/io").expanduser().resolve()]
    checkout = pkg.parent
    out.append(checkout if (checkout / "pyproject.toml").exists() else pkg)
    return out


class FsTools(WriteMixin):
    def __init__(self, gate: AccessGate, files: FilesConfig, agent: AgentConfig, *,
                 registered_keys: Callable[[], set[str]], home: Path | None = None,
                 undo_root: Path | None = None, on_always=None):
        self._gate = gate
        self._files = files
        self._agent = agent
        self._registered = registered_keys
        self.home = (home or Path.home()).resolve()
        self._undo_root = (undo_root or Path("~/.local/share/io/agent-undo").expanduser()).resolve()
        self._private = [(p, "IO's own program and data") for p in
                         _io_private_dirs() + [self._undo_root]]
        self._private += [(self.home / d, "your keys, keychains, browser profiles, the trash "
                                          "or IO's own settings") for d in _HARD_DENY_HOME]
        sysdirs = [Path(x) for x in _SYSTEM_POSIX]
        sysdirs += [Path(os.environ[e]) for e in _SYSTEM_ENV if os.environ.get(e)]
        self._private += [(p, "the operating system's own folders") for p in sysdirs]
        self._noise = [g for g in files.exclude_globs if any(n in g for n in _NOISE)]
        self._hard_globs = [g for g in files.exclude_globs
                            if g not in self._noise and not any(e in g for e in _SOFT_ENV)]
        self._task_access: list[Path] = []
        self._on_always = on_always
        self._seen: dict[str, str] = {}      # path -> sha256 when read_file saw it
        self.begin_run("adhoc")

    # --- authorization ---------------------------------------------------
    def roots_text(self) -> str:
        roots = [str(r) for r in self._gate.roots]
        return ", ".join(roots) if roots else "(none configured)"

    def resolve(self, raw: str) -> Path:
        raw = raw.strip()
        if raw == "~" or raw.startswith("~/") or raw.startswith("~\\"):
            p = self.home / raw[2:] if len(raw) > 1 else self.home
        else:
            p = Path(raw)
            if not p.is_absolute():
                p = self.home / p
        p = p.resolve(strict=False)
        self._check(p)
        return p

    def hard_stop_reason(self, p: Path) -> str | None:
        for private, why in self._private:
            if p == private or private in p.parents:
                return why
        if p == p.parent:
            return "a whole drive or the filesystem root (too broad; name a folder)"
        if self._glob_hit(p, self._hard_globs):
            return "private keys and credential files"
        return None

    @staticmethod
    def _glob_hit(p: Path, globs: list[str]) -> bool:
        s = p.as_posix()
        if os.name == "nt":
            s = s.lower()
        return any(fnmatch.fnmatch(s, g.lower() if os.name == "nt" else g) for g in globs)

    def _check(self, p: Path) -> None:
        why = self.hard_stop_reason(p)
        if why:
            raise HardStop(f"{p}: off-limits. IO never works in {why}, even with the user's "
                           "OK. Tell the user in one line, and give them the steps to do "
                           "it themselves in a terminal or file manager.")
        if any(a == p or a in p.parents for a in self._task_access):
            return
        try:
            self._gate.assert_allowed(p, registered_keys=self._registered(),
                                      check_excludes=False)
        except AccessDenied:
            folder = p if p.is_dir() else p.parent
            while not folder.exists() and folder != folder.parent:
                folder = folder.parent
            if self.hard_stop_reason(folder):
                raise HardStop(f"{p}: off-limits (too broad to allow). Name a folder.") from None
            if folder == self.home or folder in self.home.parents:
                raise ToolError(f"{p}: that is the whole home folder, too broad to ask for. "
                                "Don't guess a path: find the folder the user named with "
                                f"list_dir or glob under {self.roots_text()}, then use it.") from None
            raise NeedAccess(p, folder, self.roots_text()) from None

    def check_write(self, p: Path) -> None:
        """Extra rule for changes: git internals are never edited by hand."""
        if ".git" in p.parts:
            raise HardStop(f"{p}: inside .git. IO never edits git's own files, even with the "
                           "user's OK. Tell the user, and suggest the git command to use.")

    # --- access the user grants -----------------------------------------
    def allow_task(self, folder: Path) -> None:
        folder = Path(folder)
        if not any(a == folder or a in folder.parents for a in self._task_access):
            self._task_access.append(folder)

    def allow_always(self, folder: Path) -> None:
        self.allow_task(folder)
        if self._on_always is not None:
            self._on_always(Path(folder))

    def reachable(self, p: Path) -> bool:
        try:
            self._check(p)
            return True
        except ToolError:
            return False

    def paths_in(self, name: str, args: dict) -> list[str]:
        """The path arguments a call carries, for pre-flight access checks."""
        spec = TOOLS_BY_NAME.get(name)
        if spec is None:
            return []
        return [str(args[k]) for k in ("path", "src", "dst", "root")
                if k in spec.params and args.get(k)]

    def preflight(self, name: str, args: dict) -> None:
        """Raise NeedAccess / HardStop for any path the call touches; other
        problems are left for the call itself to report."""
        for raw in self.paths_in(name, args):
            try:
                self.resolve(raw)
            except (NeedAccess, HardStop):
                raise
            except ToolError:
                pass

    def begin_run(self, tag) -> None:
        super().begin_run(tag)
        self._task_access = []

    def _visible(self, p: Path) -> bool:
        if p.is_symlink():
            return False
        hidden = self._noise + self._hard_globs
        if self._glob_hit(p, hidden) or (p.is_dir() and self._glob_hit(p / "_", hidden)):
            return False
        return True

    # --- dispatch --------------------------------------------------------
    def run(self, name: str, args: dict) -> str | WriteOutcome:
        spec = TOOLS_BY_NAME.get(name)
        if spec is None:
            raise ToolError(f"unknown tool '{name}'. Tools: {', '.join(TOOLS_BY_NAME)}")
        return getattr(self, name)(**validate_args(spec, args))

    # --- tools -----------------------------------------------------------
    def list_dir(self, path: str, depth: int = 1) -> str:
        root = self.resolve(path)
        if not root.is_dir():
            raise ToolError(f"{root}: not a folder")
        depth = max(1, min(depth, 3))
        lines: list[str] = []

        def walk(d: Path, level: int):
            try:
                entries = sorted(d.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower()))
            except OSError:
                return
            for e in entries:
                if len(lines) >= _LIST_CAP or not self._visible(e):
                    continue
                rel = e.relative_to(root).as_posix()
                if e.is_dir():
                    lines.append(f"{rel}/")
                    if level < depth:
                        walk(e, level + 1)
                else:
                    try:
                        lines.append(f"{rel}  ({e.stat().st_size} bytes)")
                    except OSError:
                        lines.append(rel)

        walk(root, 1)
        more = "\n…more entries not shown" if len(lines) >= _LIST_CAP else ""
        return f"{root}:\n" + ("\n".join(lines) or "(empty)") + more

    def _files_under(self, root: Path, file_glob: str | None):
        # a pattern without '/' filters by file name (grep's '*.md'); one with
        # '/' matches the path relative to root, pathlib-style
        rx = glob_regex(file_glob.lstrip("/")) if file_glob else None
        by_name = bool(file_glob) and "/" not in file_glob
        for d, dirs, files in os.walk(root):
            cancel.check()
            dp = Path(d)
            dirs[:] = sorted(x for x in dirs if self._visible(dp / x))
            for f in sorted(files):
                fp = dp / f
                if rx and not rx.match(f if by_name else fp.relative_to(root).as_posix()):
                    continue
                if self._visible(fp):
                    yield fp

    def glob(self, pattern: str, root: str) -> str:
        base = self.resolve(root)
        if not base.is_dir():
            raise ToolError(f"{base}: not a folder")
        cap = self._agent.max_matches
        rx = glob_regex(pattern.lstrip("/"))
        hits: list[str] = []
        for fp in self._files_under(base, None):
            rel = fp.relative_to(base).as_posix()
            if rx.match(rel):
                hits.append(rel)
                if len(hits) > cap:
                    break
        more = f"\n…more than {cap} matches; narrow the pattern" if len(hits) > cap else ""
        return f"{base}:\n" + ("\n".join(hits[:cap]) or "(no matches)") + more

    def _text_of(self, fp: Path) -> str | None:
        """Text of a file for grep, or None (too big, binary, unreadable)."""
        try:
            if fp.stat().st_size > self._files.max_file_bytes:
                return None
            if fp.suffix.lower() in _DOC_SUFFIXES:
                from io_assistant.files.extract import read_document
                doc = read_document(fp, self._files)
                return doc.text if doc.status == "ok" or doc.text else None
            raw = fp.read_bytes()
        except OSError:
            return None
        info = detect(raw)
        return decode_text(raw, info) if info.is_text else None

    def grep(self, pattern: str, root: str, glob: str | None = None) -> str:
        try:
            rx = re.compile(pattern)
        except re.error as e:
            raise ToolError(f"bad regular expression: {e}") from None
        base = self.resolve(root)
        if not base.exists():
            raise ToolError(f"{base}: does not exist")
        hits, more = self._grep_hits(rx, base, glob)
        if hits or not glob:
            body = "\n".join(hits) or "(no matches)"
        else:
            hits, more = self._grep_hits(rx, base, None)
            body = (f"(no matches in files matching '{glob}'. Matches in other files:)\n"
                    + "\n".join(hits)) if hits else "(no matches in any file)"
        tail = f"\n…more than {self._agent.max_matches} matches; narrow the search" if more else ""
        shown = base.parent if base.is_file() else base
        return f"{shown}:\n{body}{tail}"

    def _grep_hits(self, rx: re.Pattern, base: Path, glob: str | None) -> tuple[list[str], bool]:
        if base.is_file():
            files, rel_to = [base], base.parent
        else:
            files, rel_to = self._files_under(base, glob), base
        cap = self._agent.max_matches
        hits: list[str] = []
        for fp in files:
            cancel.check()
            text = self._text_of(fp)
            if text is None:
                continue
            rel = fp.relative_to(rel_to).as_posix()
            for n, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{rel}:{n}: {line.strip()[:_LINE_CHARS]}")
                    if len(hits) > cap:
                        return hits[:cap], True
        return hits, False

    def read_file(self, path: str, offset: int = 1, limit: int | None = None) -> str:
        fp = self.resolve(path)
        if fp.is_dir():
            raise ToolError(f"{fp}: is a folder; use list_dir")
        if not fp.is_file():
            raise ToolError(f"{fp}: does not exist")
        size = fp.stat().st_size
        cap = self._agent.read_line_limit
        limit = max(1, min(limit or cap, cap))
        start = max(1, offset)
        if size > self._agent.read_max_bytes:
            raise ToolError(f"{fp}: too large to open ({size} bytes). Tell the user, and "
                            f"suggest `sed -n '{start},{start + limit - 1}p' {fp}` to look at a "
                            "range, or `grep` for a word.")
        if fp.suffix.lower() in _DOC_SUFFIXES or size <= self._files.max_file_bytes:
            text = self._text_of(fp) if fp.suffix.lower() in _DOC_SUFFIXES else None
            if text is None:
                raw = fp.read_bytes()
                info = detect(raw)
                if not info.is_text:
                    raise ToolError(f"{fp}: a binary file (not text), so IO can't show or edit "
                                    "it. It can copy or move it, though.")
                text = decode_text(raw, info)
            self._note_seen(fp)
            lines = text.split("\n")
            if lines and lines[-1] == "":
                lines.pop()
            chunk = lines[start - 1:start - 1 + limit]
            end = start + len(chunk) - 1
            return (f"{fp} [lines {start}-{end} of {len(lines)} lines]\n"
                    + (self._numbered(chunk, start) or "(no lines in that range)"))
        return self._read_range(fp, size, start, limit)

    @staticmethod
    def _numbered(chunk: list[str], start: int) -> str:
        out = []
        for n, ln in enumerate(chunk, start):
            if len(ln) > _LONG_LINE:
                ln = ln[:_LONG_LINE] + f"…[line continues, {len(ln) - _LONG_LINE} more chars]"
            out.append(f"{n:>6}\t{ln}")
        return "\n".join(out)

    def _read_range(self, fp: Path, size: int, start: int, limit: int) -> str:
        """A big text file: stream only the requested lines (never the whole file)."""
        with open(fp, "rb") as f:
            head = f.read(16384)
        info = detect(head)
        if not info.is_text:
            raise ToolError(f"{fp}: a binary file (not text), so IO can't show or edit it.")
        enc = ("utf-16" if info.encoding.startswith("utf-16")
               else "utf-8-sig" if info.bom else info.encoding)
        chunk: list[str] = []
        with open(fp, "rb") as raw:
            for n, ln in enumerate(io.TextIOWrapper(raw, encoding=enc, errors="replace"), 1):
                if n >= start:
                    chunk.append(ln.rstrip("\n"))
                    if len(chunk) >= limit:
                        break
        self._note_seen(fp)
        end = start + len(chunk) - 1
        return (f"{fp} [lines {start}-{end}; a big file ({size} bytes), total lines not "
                f"counted — page with offset]\n"
                + (self._numbered(chunk, start) or "(no lines in that range)"))

    def stat(self, path: str) -> str:
        p = self.resolve(path)
        if not p.exists():
            raise ToolError(f"{p}: does not exist")
        st = p.stat()
        kind = "folder" if p.is_dir() else "file"
        mtime = dt.datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds")
        return f"{p}: {kind}, {st.st_size} bytes, modified {mtime}"
