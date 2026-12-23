from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from io_assistant.config import FilesConfig
from io_assistant.files.aliases import (
    after_verb_re, open_verb_re, rearrange_requested, verb_in, REARRANGE_WORDS)
from io_assistant.files.folders import FolderResult, find_folders
from io_assistant.files.paths import AccessGate

__all__ = [
    "FileCommand", "classify_file_command",
    "ResolveResult", "resolve_register_target", "resolve_folder", "open_precheck",
]

_PATH_RE = re.compile(r"([A-Za-z]:\\[^\"\n]+|/[^\"\n]+|~[/\\][^\"\n]+)")
_ADD_TO_FILES_RE = re.compile(
    r"\badd\s+(?:the\s+)?[\w .\-/]+\s+to\s+(?:your|my)\s+files\b", re.I)
_AFTER_VERB_RE = after_verb_re()      # verbs: files/aliases.py
_OPEN_RE = open_verb_re()          # verbs: files/aliases.py
_FOLDERISH_RE = re.compile(
    r"\b(folders?|director(?:y|ies)|album|gallery|photos?|pictures?|pics?|videos?|notes?|trip)\b", re.I)
_STOPWORDS = {"the", "my", "a", "folder", "directory", "called", "named",
              "in", "under", "at", "of", "files", "file"}


@dataclass
class FileCommand:
    action: Literal["register", "search", "open"]
    path: str | None = None
    phrase: str | None = None
    verb: str | None = None          # the alias used ("organise", "index", ...)
    rearrange: bool = False          # also asked to move/rename (IO never does)
    original: str = ""               # the user's message (for "continue the thread")


def classify_file_command(text: str) -> FileCommand:
    cmd = _classify_file_command(text)
    cmd.original = text.strip()
    return cmd


def _classify_file_command(text: str) -> FileCommand:
    t = text.strip()
    path_m = _PATH_RE.search(t)
    path = path_m.group(1).strip().rstrip(".") if path_m else None
    verb = verb_in(t, path is not None)
    if verb is None and _ADD_TO_FILES_RE.search(t):
        verb = "add"
    if verb is not None:
        phrase = None
        if path is None:
            am = _AFTER_VERB_RE.search(t)
            if am:
                phrase = am.group(1).strip().rstrip(".?!")
                # "organise X and rename the files": the folder is X
                phrase = re.split(r"\s*(?:,|\band\b|\bthen\b)\s*(?=" + REARRANGE_WORDS + r")",
                                  phrase, maxsplit=1, flags=re.I)[0].strip()
        return FileCommand("register", path=path, phrase=phrase, verb=verb,
                           rearrange=rearrange_requested(t))
    om = _OPEN_RE.search(t)
    if om and _FOLDERISH_RE.search(t):
        rest = om.group(2).strip().rstrip(".?!")
        rest = re.sub(r"^(the|my)\s+", "", rest, flags=re.I)
        return FileCommand("open", path=path, phrase=rest)
    return FileCommand("search", path=path)


_FOLDER_WORD = re.compile(r"\b(?:folders?|director(?:y|ies))\b", re.I)
_SECOND_CLAUSE = re.compile(r"\b(?:and then|and|then|also|but)\b|[,;]", re.I)


def open_precheck(text: str) -> FileCommand | None:
    """"Open / pull up / show my work folder": an open verb + a folder or
    directory word, one clause. Deterministic, so the router (a model call) is
    skipped. Anything compound or without "folder" goes the normal way."""
    t = (text or "").strip()
    cmd = classify_file_command(t)
    if cmd.action != "open" or not (cmd.phrase or cmd.path):
        return None
    if cmd.path is None:
        if not _FOLDER_WORD.search(t) or _SECOND_CLAUSE.search(cmd.phrase or ""):
            return None
    return cmd


ResolveResult = FolderResult     # back-compat name


def resolve_register_target(phrase: str, session, gate: AccessGate,
                            config: FilesConfig, *, home: Path | None = None) -> FolderResult:
    """Folder named in an index/organise command. Naming it is the grant, so
    the search also covers the user's home (files/folders.py)."""
    return find_folders(phrase, session, gate, config, home=home, include_home=True)


def resolve_folder(phrase: str, session, gate: AccessGate,
                   config: FilesConfig, *, home: Path | None = None) -> FolderResult:
    """Folder named in an open/show command: gate roots and registered
    locations only (home too when the gate allows it)."""
    return find_folders(phrase, session, gate, config, home=home)
