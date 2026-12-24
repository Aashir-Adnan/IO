"""Recognise a Drive file request without the model: patterns only.

`parse` returns a `DriveIntent` (validated fields only) or None, in which case
the message routes as usual. A message must name Drive explicitly ("my Drive",
"Google Drive", "gdrive"); "hard drive", "usb drive" and the like never match."""
from __future__ import annotations

import re
from dataclasses import dataclass

_NOT_DRIVE = re.compile(r"\b(?:hard|usb|flash|external|network|optical|cd|dvd|disk|thumb|pen|"
                        r"c:|d:|e:|f:|\w:)\s*drive\b|\b[a-z]:\\?\s*drive\b", re.I)
_DRV = r"(?:(?:my|the|your)\s+)?(?:google\s+)?(?:g-?drive|drive)"
_HAS = re.compile(rf"\b(?:google\s+drive|g-?drive|(?:my|the)\s+drive|(?:to|onto|into|from)\s+drive)\b", re.I)
_THAT = re.compile(r"^(?:(?:that|this|the)\s+(?:(?:last|latest|new)\s+)?(?:attachment|file|download)"
                   r"|that|this|it)$", re.I)

_UP = re.compile(rf"^(?:please\s+)?(?:upload|back\s*up|backup|save|put|send|copy|store)\s+(?P<what>.+?)\s+"
                 rf"(?:to|on|onto|into|in)\s+(?P<rest>.+)$", re.I)
_DEST_FOLDER_AFTER = re.compile(rf"^{_DRV}(?:\s+(?:in|into|under|to)\s+(?:the\s+)?(?P<f1>.+?)(?:\s+folder)?|"
                                rf"\s+folder\s+(?P<f2>.+?))?$", re.I)
_DEST_FOLDER_BEFORE = re.compile(rf"^(?:the\s+)?(?P<f>.+?)\s+folder\s+(?:in|on|of)\s+{_DRV}$", re.I)

_DL = re.compile(r"^(?:please\s+)?(?:download|get|fetch|grab|pull|bring|copy)\s+(?:me\s+)?(?:the\s+)?"
                 r"(?P<what>.+?)\s+from\s+(?P<src>.+)$", re.I)
_SRC_PLAIN = re.compile(rf"^{_DRV}(?:\s+folder\s+(?P<f>.+))?$", re.I)
_SRC_FOLDER_IN = re.compile(rf"^(?:the\s+)?(?P<f>.+?)\s+folder\s+(?:in|on|of)\s+{_DRV}$", re.I)
_SRC_BARE_IN = re.compile(rf"^(?:the\s+)?(?P<f>.+?)\s+(?:in|on)\s+{_DRV}$", re.I)
_TO = re.compile(r"^(?P<src>.+?)\s+(?:to|into)\s+(?P<dest>.+)$", re.I)

_LIST = re.compile(r"^(?:please\s+)?(?:what\s+(?:files|stuff|documents|docs)\s+do\s+i\s+have\s+(?:in|on)|what(?:'s|\s+is|\s+are)?(?:\s+(?:files|stuff|things)(?:\s+(?:are|is))?)?\s+(?:in|on|inside)|"
                   r"show(?:\s+me)?|list|open|browse)\s+(?:(?:all\s+)?(?:the\s+)?(?:files|contents)\s+"
                   r"(?:in|of|on)\s+)?(?P<src>.+)$", re.I)
# "list my Drive files", "show me the docs in my google drive", "what's on gdrive"
_LIST_OWN = re.compile(rf"^(?:please\s+)?(?:show(?:\s+me)?|list|open|browse|what(?:'s|\s+is|\s+are)?)\s+"
                       rf"(?:all\s+)?(?:(?:of\s+)?{_DRV})\s+(?:files|docs|documents|contents|stuff|folders?)$", re.I)
_SEARCH_IN = re.compile(rf"^(?:please\s+)?(?:find|search\s+for|look\s+for|locate)\s+(?:the\s+)?(?P<what>.+?)\s+"
                        rf"(?:in|on)\s+{_DRV}$", re.I)
_SEARCH_FOR = re.compile(rf"^(?:please\s+)?search\s+{_DRV}\s+for\s+(?:the\s+)?(?P<what>.+)$", re.I)


@dataclass
class DriveIntent:
    action: str                    # upload | download | list | search
    what: str = ""                 # local file/folder phrase (upload) or Drive file name (download/search)
    folder: str | None = None      # Drive folder path (destination under IO uploads, or source folder)
    dest: str | None = None        # local destination folder phrase (download)
    that: bool = False             # "upload that": the file IO touched last


def _clean(s: str | None) -> str | None:
    s = (s or "").strip().strip("\"'").strip()
    return s or None


def _src(src: str) -> tuple[bool, str | None]:
    """(is a Drive source, folder path) for "my Drive" / "my Drive folder X" / "X in my Drive"."""
    src = src.strip()
    for rx in (_SRC_PLAIN, _SRC_FOLDER_IN, _SRC_BARE_IN):
        m = rx.match(src)
        if m:
            return True, _clean(m.groupdict().get("f"))
    return False, None


def parse(text: str) -> DriveIntent | None:
    t = " ".join((text or "").split()).rstrip("?.! ")
    if not t or _NOT_DRIVE.search(t) or not _HAS.search(t):
        return None

    m = _SEARCH_IN.match(t) or _SEARCH_FOR.match(t)
    if m:
        return DriveIntent("search", what=m["what"].strip())

    m = _DL.match(t)
    if m:
        src, dest = m["src"], None
        # a trailing "to <local folder>" only counts after the Drive part
        mt = _TO.match(src)
        ok, folder = _src(mt["src"]) if mt else (False, None)
        if ok:
            dest = _clean(mt["dest"])
        else:
            ok, folder = _src(src)
        if ok:
            return DriveIntent("download", what=m["what"].strip(), folder=folder, dest=dest)
        return None

    m = _UP.match(t)
    if m:
        what, rest = m["what"].strip(), m["rest"].strip()
        folder = None
        d = _DEST_FOLDER_BEFORE.match(rest)
        if d:
            folder = _clean(d["f"])
        else:
            d = _DEST_FOLDER_AFTER.match(rest)
            if not d:
                return None
            folder = _clean(d["f1"] or d["f2"])
        return DriveIntent("upload", what=what, folder=folder, that=bool(_THAT.match(what)))

    if _LIST_OWN.match(t):
        return DriveIntent("list")
    m = _LIST.match(t)
    if m:
        ok, folder = _src(m["src"])
        if ok:
            return DriveIntent("list", folder=folder)
    return None
