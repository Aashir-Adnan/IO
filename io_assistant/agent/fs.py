"""Agent file tools. Deterministic Python; every path passes the AccessGate.
Read tools live here; write tools are mixed in from `write.py`.

Paths from the model are normalised here, not trusted: `~` expands to the real
home, relative paths resolve against home, and `..` / symlinks are resolved
before the gate sees them — so an escape lands outside the roots and is refused.
IO's own checkout and data dir, the undo stash, the trash, browser profiles and
keyrings are never reachable, whatever the roots say.
"""
from __future__ import annotations

import datetime as dt
import os
import re
from pathlib import Path
from typing import Callable

import io_assistant
from io_assistant.agent.tools import TOOLS_BY_NAME, ToolError, validate_args
from io_assistant.agent.write import WriteMixin, WriteOutcome
from io_assistant.config import AgentConfig, FilesConfig
from io_assistant.files.paths import AccessDenied, AccessGate

__all__ = ["FsTools", "ToolError", "WriteOutcome"]

# under home: secrets and app state the agent never reads or writes
_HARD_DENY_HOME = (".mozilla", ".config/google-chrome", ".config/chromium",
                   ".config/BraveSoftware", ".local/share/keyrings", ".password-store",
                   ".local/share/Trash", ".ssh", ".gnupg", ".aws")

_DOC_SUFFIXES = {".pdf", ".docx", ".rtf"}
_LINE_CHARS = 200
_LIST_CAP = 300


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
                 undo_root: Path | None = None):
        self._gate = gate
        self._files = files
        self._agent = agent
        self._registered = registered_keys
        self.home = (home or Path.home()).resolve()
        self._undo_root = (undo_root or Path("~/.local/share/io/agent-undo").expanduser()).resolve()
        self._private = _io_private_dirs() + [self._undo_root]
        self._private += [self.home / d for d in _HARD_DENY_HOME]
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

    def _check(self, p: Path) -> None:
        for private in self._private:
            if p == private or private in p.parents:
                raise ToolError(f"{p}: off-limits (IO's own files, the trash, or secrets)")
        try:
            self._gate.assert_allowed(p, registered_keys=self._registered())
        except AccessDenied as e:
            raise ToolError(f"{p}: access denied ({e.reason}). "
                            f"Allowed locations: {self.roots_text()}") from None

    def reachable(self, p: Path) -> bool:
        try:
            self._check(p)
            return True
        except ToolError:
            return False

    def _visible(self, p: Path) -> bool:
        if self._gate.is_excluded(p) or p.is_symlink():
            return False
        if p.is_dir() and self._gate.is_excluded(p / "_"):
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
        if b"\x00" in raw[:8192]:
            return None
        return raw.decode("utf-8", errors="replace")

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
        if fp.stat().st_size > self._files.max_file_bytes:
            raise ToolError(f"{fp}: too large ({fp.stat().st_size} bytes)")
        text = self._text_of(fp)
        if text is None:
            raise ToolError(f"{fp}: binary or unreadable file")
        self._note_seen(fp)
        lines = text.splitlines()
        cap = self._agent.read_line_limit
        limit = max(1, min(limit or cap, cap))
        start = max(1, offset)
        chunk = lines[start - 1:start - 1 + limit]
        body = "\n".join(f"{n:>6}\t{ln}" for n, ln in enumerate(chunk, start))
        end = start + len(chunk) - 1
        return (f"{fp} [lines {start}-{end} of {len(lines)} lines]\n"
                + (body or "(no lines in that range)"))

    def stat(self, path: str) -> str:
        p = self.resolve(path)
        if not p.exists():
            raise ToolError(f"{p}: does not exist")
        st = p.stat()
        kind = "folder" if p.is_dir() else "file"
        mtime = dt.datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds")
        return f"{p}: {kind}, {st.st_size} bytes, modified {mtime}"
