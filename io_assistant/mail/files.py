"""Gate-checked folder and file lookup for mail attachments (no model).

Downloads: a named folder is found like the "index this folder" command does
(naming it is the grant, so home is searched too) — or a typed path. IO's own
data/checkout, hidden folders and excluded globs are never targets.
Sends: a file is readable only if the AccessGate allows it (registered paths +
allowlist roots), or it sits in IO's own mail download folder. A bare name is
matched against the file index; if several match the user is asked which."""
from __future__ import annotations

import os
import re
from pathlib import Path

from sqlalchemy import select

from io_assistant.db import models as m
from io_assistant.files.paths import AccessDenied
from io_assistant.mail import attachments as att


def _is_path(s: str) -> bool:
    return s.startswith(("~", "/")) or bool(re.match(r"^[A-Za-z]:[\\/]", s))


class MailFiles:
    def __init__(self, session, gate, config, *, home: Path | None = None, folder_not_one=None):
        self._s, self._gate, self._cfg = session, gate, config
        self._home = home
        self._not_one = folder_not_one
        self.default_dir = Path(os.path.expanduser(att.DEFAULT_DIR))

    def _keys(self) -> set[str]:
        from io_assistant.files.store import FileIndex
        return FileIndex(lambda: self._s).authorized_keys(self._s)

    def _private(self, p: Path) -> bool:
        from io_assistant.agent.fs import _io_private_dirs
        return any(p == d or d in p.parents for d in _io_private_dirs())

    # --- download target ---------------------------------------------------------
    def folder(self, phrase: str) -> tuple[Path | None, str]:
        if self._gate is None:
            return None, ("Naming a folder needs file access turned on in settings. "
                          f"Otherwise I save to {att.DEFAULT_DIR}.")
        phrase = phrase.strip().strip("\"'")
        if _is_path(phrase):
            p = Path(os.path.expanduser(phrase))
            if p.is_dir() and not self._private(p.resolve()) and not self._gate.is_excluded(p / "_") \
                    and not any(x.startswith(".") for x in p.resolve().parts[1:]):
                return p.resolve(), ""
            return None, f"I can't save into {phrase} (it isn't a folder I can use)."
        from io_assistant.files.command import resolve_register_target
        res = resolve_register_target(phrase, self._s, self._gate, self._cfg, home=self._home)
        if res.kind == "one":
            return res.path, ""
        if self._not_one:
            return None, self._not_one(res, "save to")
        return None, f"I couldn't find a folder called {phrase}."

    # --- file to send ------------------------------------------------------------
    def file(self, phrase: str) -> tuple[Path | None, str]:
        phrase = phrase.strip().strip("\"'")
        if _is_path(phrase):
            return self._vet(Path(os.path.expanduser(phrase)), phrase)
        own = self.default_dir / phrase
        if own.is_file():
            return own, ""
        if self._gate is None:
            return None, "I can only attach files once file access is turned on, or give me a path."
        words = [w for w in re.split(r"[\s_\-.]+", phrase.lower()) if w]
        rows = self._s.execute(select(m.FileNode.path, m.FileNode.mtime).where(
            m.FileNode.kind == "file")).all()
        keys = self._keys()
        hits = []
        for path, mtime in rows:
            n = Path(path).name.lower()
            if (phrase.lower() == n if "." in phrase else all(w in n for w in words)):
                if self._gate.is_allowed(Path(path), registered_keys=keys) and Path(path).is_file():
                    hits.append((mtime, Path(path)))
        hits.sort(key=lambda t: (t[0] is not None, t[0]), reverse=True)
        if not hits:
            return None, (f"I couldn't find a file called {phrase} in the folders I can see. "
                          f"Give me its full path.")
        if len({p.name for _, p in hits}) > 1 or len(hits) > 1:
            names = "\n".join(f"{i}. {p}" for i, (_, p) in enumerate(hits[:5], 1))
            return None, f"I found more than one file like that:\n{names}\nGive me the path of the one you mean."
        return hits[0][1], ""

    def _vet(self, p: Path, shown: str) -> tuple[Path | None, str]:
        if self._gate is None:
            return None, "I can only attach files once file access is turned on."
        try:
            p = self._gate.resolve(str(p))
            if p.parent == self.default_dir.resolve():
                return (p, "") if p.is_file() else (None, f"I couldn't find {shown}.")
            self._gate.assert_allowed(p, registered_keys=self._keys())
        except AccessDenied as e:
            return None, f"I can't read {shown}: {e.reason}. Register its folder first."
        if self._private(p):
            return None, f"I can't read {shown}: it's inside IO's own data."
        return (p, "") if p.is_file() else (None, f"I couldn't find {shown}.")
