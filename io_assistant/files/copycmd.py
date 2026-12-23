"""Chat phrasings for copying files and folders — deterministic, no model.

"copy my Photos folder to Backup", "put a copy of report.pdf in Archive",
"duplicate my invoices folder". `parse_copy` recognises the ask; `resolve_ref`
turns each spoken name into a path with the folder-name resolver
(files/folders.py) or a bounded file-name search, and says "which one?" only
when a name matches several places.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

__all__ = ["CopyAsk", "parse_copy", "Ref", "resolve_ref", "manual_command", "copy_answer"]

_POLITE = r"^\s*(?:(?:ok|okay|so|and|then|hey)\W+)?(?:(?:please|pls)\s+)?(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?)?"
_TAIL = r"\s*(?:please|pls|for me)?\s*[?.!]*\s*$"
_TO = re.compile(r"\s+(?:to|into|onto|in|inside)\s+(?!.*\s+(?:to|into|onto)\s+)", re.I)
_TO_STRICT = re.compile(r"\s+(?:to|into|onto)\s+(?!.*\s+(?:to|into|onto)\s+)", re.I)
_COPY_TO = re.compile(_POLITE + r"copy\s+(?P<body>.+?)" + _TAIL, re.I)
_PUT_COPY = re.compile(_POLITE + r"(?:put|make|save|drop|create)\s+(?:me\s+)?a\s+copy\s+of\s+(?P<body>.+?)" + _TAIL, re.I)
_DUPLICATE = re.compile(_POLITE + r"(?:duplicate|clone)\s+(?P<body>.+?)" + _TAIL, re.I)
_NOT_PATHLIKE = re.compile(r"^(?:that|this|it|them|those|these|me|everything|text|"
                           r"paste|and|editing|editor|the text|the above)\b", re.I)
_CLIPBOARD = re.compile(r"\bclipboard\b|\bcopy\s+and\s+paste\b", re.I)
_TRIM = re.compile(r"^(?:(?:my|the|our|a|that|this)\s+)+", re.I)
_SUFFIX = re.compile(r"\s+(?:folder|directory|dir|file|document)$", re.I)


@dataclass(frozen=True)
class CopyAsk:
    src: str
    dst: str | None


def _clean(phrase: str, keep_in: bool = False) -> str:
    p = phrase.strip().strip("\"'").strip()
    p = _TRIM.sub("", p)
    p = _SUFFIX.sub("", p)
    return p.strip()


def parse_copy(text: str) -> CopyAsk | None:
    t = (text or "").strip()
    if not t or _CLIPBOARD.search(t):
        return None
    m = _PUT_COPY.match(t)
    if m:
        body = m.group("body")
        parts = _TO.split(body, maxsplit=1)
        # "put a copy of the Photos folder in Documents in Backup" is ambiguous; take the last
        if len(parts) == 2:
            return _ask(parts[0], parts[1])
        return _ask(body, None)
    m = _DUPLICATE.match(t)
    if m:
        return _ask(m.group("body"), None)
    m = _COPY_TO.match(t)
    if m:
        body = m.group("body")
        if _NOT_PATHLIKE.match(body.strip()):
            return None
        parts = _TO_STRICT.split(body, maxsplit=1)
        if len(parts) == 2:
            return _ask(parts[0], parts[1])
        return None                       # "copy X" alone: nothing says where
    return None


def _ask(src: str, dst: str | None) -> CopyAsk | None:
    s = _clean(src)
    d = _clean(dst) if dst else None
    if not s or len(s.split()) > 8 or _NOT_PATHLIKE.match(s):
        return None
    if d is not None and (not d or len(d.split()) > 8):
        return None
    return CopyAsk(s, d)


# --- resolving names ------------------------------------------------------
@dataclass
class Ref:
    kind: str                       # one | many | none
    path: Path | None = None
    candidates: list[Path] | None = None
    raw: str | None = None          # a path the user typed: passed through as is


def _pathlike(p: str) -> bool:
    return p.startswith(("~", "/", "./", "../")) or "\\" in p or bool(re.match(r"^[A-Za-z]:", p)) \
        or ("/" in p and not re.search(r"\s+in\s+", p))


_FILE_NAME = re.compile(r"^[^/\\]+\.[A-Za-z0-9]{1,8}$")
_SKIP = {"node_modules", "__pycache__", "site-packages", ".git", ".cache", ".venv",
         "venv", "snap", "flatpak", "steamapps", "appdata"}


def _find_files(name: str, roots: list[Path], *, stem: bool, budget_s: float = 2.0,
                cap: int = 20000) -> list[Path]:
    want = name.lower()
    found: list[Path] = []
    seen = 0
    t0 = time.monotonic()
    for root in roots:
        for d, dnames, fnames in os.walk(root):
            dnames[:] = [x for x in dnames if x.lower() not in _SKIP and not x.startswith(".")]
            for f in fnames:
                seen += 1
                n = f.lower()
                if n == want or (stem and Path(n).stem == want and not Path(n).stem.startswith(".")):
                    found.append(Path(d) / f)
            if seen > cap or time.monotonic() - t0 > budget_s:
                return found
    return found


def resolve_ref(phrase: str, *, session, gate, config, home: Path, tools,
                want_file: bool, index_paths=None) -> Ref:
    """A spoken source/destination -> path. Typed paths pass through (the
    agent asks for access if they're outside the allowed places)."""
    from io_assistant.files.folders import find_folders

    if _pathlike(phrase):
        return Ref("one", raw=phrase)
    if want_file and _FILE_NAME.match(phrase):
        roots = [r for r in gate.roots if r.is_dir()] + [home]
        seen, hits = set(), []
        for p in _find_files(phrase, roots, stem=False):
            if p.resolve() not in seen and not tools.hard_stop_reason(p.resolve()):
                seen.add(p.resolve())
                hits.append(p)
        if len(hits) == 1:
            return Ref("one", path=hits[0])
        if hits:
            return Ref("many", candidates=sorted(hits, key=lambda p: (len(p.parts), str(p)))[:6])
        return Ref("none")
    res = find_folders(phrase, session, gate, config, home=home, include_home=True)
    if res.kind == "one":
        return Ref("one", path=res.path)
    if res.kind == "many":
        return Ref("many", candidates=list(res.candidates))
    if want_file and not _FILE_NAME.match(phrase):
        # "duplicate the budget file": a file whose name minus extension matches
        roots = [r for r in gate.roots if r.is_dir()] + [home]
        hits = [p for p in _find_files(phrase, roots, stem=True)
                if not tools.hard_stop_reason(p.resolve())]
        if len(hits) == 1:
            return Ref("one", path=hits[0])
        if hits:
            return Ref("many", candidates=sorted(hits, key=lambda p: (len(p.parts), str(p)))[:6])
    return Ref("none")


def tilde(p: str | Path) -> str:
    """/home/me/Documents -> ~/Documents, for short messages."""
    s, home = str(p), str(Path.home())
    return "~" + s[len(home):] if s == home or s.startswith(home + os.sep) else s


def _q(s: str) -> str:
    s = tilde(s)
    if s.startswith("~/"):
        return '~/"' + s[2:].replace('"', '\\"') + '"'
    return '"' + s.replace('"', '\\"') + '"'


def manual_command(src: str, dst: str | None) -> str:
    return f"cp -a {_q(src)} {_q(dst)}" if dst else f"cp -a {_q(src)} {_q(tilde(src) + ' copy')}"


def _size(n: int) -> str:
    x = float(n)
    for u in ("B", "KB", "MB", "GB"):
        if x < 1024 or u == "GB":
            return f"{int(x)} B" if u == "B" else f"{x:.1f} {u}"
        x /= 1024
    return f"{n} B"


def copy_answer(outcomes, src_label: str, dst_raw: str | None) -> str:
    """The reply for a deterministic copy, from the loop's outcomes. No model."""
    if not outcomes:
        return "I didn't copy anything."
    bad = next((o for o in outcomes if not o.ok), None)
    first_src = outcomes[0].call.args.get("src", src_label)
    if bad is not None:
        if bad.declined:
            return ("Okay, I haven't copied anything. If you change your mind, say so — or do "
                    f"it yourself with `{manual_command(first_src, dst_raw)}`.")
        reason = bad.text.removeprefix("error: ")
        if bad.hard:
            why = re.search(r"never works in (.+?), even with", reason)
            what = why.group(1) if why else "that place"
            return (f"I never work in {what}, so I can't copy that. You can do it yourself "
                    f"in a terminal: `{manual_command(first_src, dst_raw)}`")
        return f"I couldn't copy that: {reason.splitlines()[0]}"
    files = nbytes = 0
    target = None
    for o in outcomes:
        u = o.undo or {}
        if u.get("op") == "copy":
            files += len(u.get("files", []))
            nbytes += sum(f[1] for f in u.get("files", []))
            target = target or u.get("root")
    last = outcomes[-1].text
    name = Path(first_src).name
    where = target or dst_raw or "its folder"
    msg = (f"Copied {name} ({files} file{'s' if files != 1 else ''}, {_size(nbytes)}) "
           f"to {tilde(where)}.")
    m = re.search(r"\((.+? already existed there.+?)\)", last)
    if m:
        msg += f" The name was taken, so I used {Path(target).name}; nothing was overwritten."
    m = re.search(r"Also: (.+)$", last)
    if m:
        msg += f" {m.group(1)}"
    if "Stopped at the per-call limit" in last:
        msg += (" It is a very large folder and I stopped early; ask me to continue the copy "
                "and I'll pick up where I left off.")
    return msg
