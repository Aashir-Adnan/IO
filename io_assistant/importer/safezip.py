"""Read an export file (a zip or a bare JSON/HTML file) as untrusted input.

Nothing is ever extracted to disk (so a "../" member name can't go anywhere)
and nothing is executed. Only members whose names look like a conversation
dump are read, at most `max_members` of them. Each is capped at `max_member`
bytes, counted while decompressing (the size a zip declares is not trusted), so a
zip bomb stops at the cap rather than filling memory."""
from __future__ import annotations

import posixpath
import zipfile
from pathlib import Path
from typing import Iterator

__all__ = ["ExportTooLarge", "MAX_MEMBER", "MAX_UPLOAD", "read_members"]

MAX_UPLOAD = 2 * 1024 ** 3        # the uploaded file itself
MAX_MEMBER = 256 * 1024 ** 2      # one decompressed JSON/HTML member
MAX_TOTAL = 768 * 1024 ** 2       # all members read from one zip, together
_CHUNK = 1024 * 1024


class ExportTooLarge(Exception):
    pass


def _interesting(name: str) -> bool:
    """Member names worth opening: JSON anywhere (detection is by shape, not
    name), plus the Gemini My Activity HTML. Images, chat.html and the rest
    are skipped unread."""
    base = posixpath.basename(name).lower()
    if base.startswith("._") or "__macosx" in name.lower():
        return False
    if base.endswith(".json"):
        return True
    return base.endswith(".html") and "activity" in base


def _read_capped(fh, cap: int) -> bytes:
    out = bytearray()
    while True:
        chunk = fh.read(_CHUNK)
        if not chunk:
            return bytes(out)
        out += chunk
        if len(out) > cap:
            raise ExportTooLarge(f"a file in the export is over {cap // 1024 ** 2} MB")


def read_members(path: str | Path, *, max_member: int = MAX_MEMBER,
                 max_total: int = MAX_TOTAL, max_members: int = 64
                 ) -> Iterator[tuple[str, bytes]]:
    """Yield (member name, bytes) for each candidate file in the export."""
    p = Path(path)
    if p.stat().st_size > MAX_UPLOAD:
        raise ExportTooLarge("the export is over 2 GB")
    if not zipfile.is_zipfile(p):
        with p.open("rb") as fh:
            yield p.name, _read_capped(fh, max_member)
        return
    total = 0
    seen = 0
    with zipfile.ZipFile(p) as z:
        for info in z.infolist():
            if info.is_dir() or not _interesting(info.filename):
                continue
            seen += 1
            if seen > max_members:
                raise ExportTooLarge("the export has too many data files")
            if info.file_size > max_member:          # cheap early refusal
                raise ExportTooLarge(
                    f"a file in the export is over {max_member // 1024 ** 2} MB")
            with z.open(info) as fh:
                data = _read_capped(fh, max_member)   # the real, counted cap
            total += len(data)
            if total > max_total:
                raise ExportTooLarge("the export's data files are too large together")
            yield info.filename, data
