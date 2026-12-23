"""Attachments, both ways. Deterministic; no model.

Incoming: list a message's parts, download one into a folder without ever
overwriting, and warn about risky types. Attachments are untrusted data: IO
only writes bytes to disk (mode 0600, never executable) — it never opens,
runs or previews them. Outgoing: `OutFile` pins a file the user asked to send
(path + size + sha256) so the confirmed message is exactly the shown one.

`fetch_attachment(client, message_id, attachment_id, dest_dir)` is the entry
point other features call (e.g. "save that attachment to Drive")."""
from __future__ import annotations

import base64
import hashlib
import mimetypes
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

MAX_DOWNLOAD = 100 * 1024 * 1024       # refuse bigger than this (Gmail itself caps near 50 MB)
LARGE = 25 * 1024 * 1024               # warn above this
MAX_SEND_TOTAL = 25 * 1024 * 1024      # Gmail's limit on a sent message's attachments
DEFAULT_DIR = "~/Downloads/IO/mail"

_RISKY = {
    "exe", "scr", "bat", "cmd", "com", "pif", "msi", "msp", "js", "jse", "vbs", "vbe", "wsf", "wsh",
    "ps1", "psm1", "jar", "lnk", "hta", "reg", "dll", "cpl", "apk", "app", "dmg", "iso", "sh",
}
_MACRO = {"docm", "xlsm", "pptm", "dotm", "xlam", "xltm"}


class TooLarge(Exception):
    pass


class AttachmentError(Exception):
    pass


def human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    for unit, div in (("KB", 1024), ("MB", 1024 ** 2), ("GB", 1024 ** 3)):
        if n < div * 1024 or unit == "GB":
            return f"{n / div:.1f} {unit}"
    return f"{n} B"


def risk(name: str) -> str | None:
    """A user-facing warning for a file that can run code, else None."""
    ext = (name or "").rsplit(".", 1)[-1].lower().strip() if "." in (name or "") else ""
    if ext in _RISKY:
        return (f"A .{ext} file can run code on your computer. Don't open it unless you "
                f"trust the sender and expected it.")
    if ext in _MACRO:
        return "This Office file can contain macros. Don't open it unless you expected it."
    return None


@dataclass(frozen=True)
class AttachmentInfo:
    message_id: str
    attachment_id: str            # "" when the bytes are embedded in the part
    filename: str
    mime: str
    size: int
    inline: bool = False
    embedded: str | None = field(default=None, repr=False)   # base64url data, small parts only


@dataclass
class Saved:
    path: Path
    size: int
    original: str
    renamed: bool
    risky: str | None
    large: bool = False


def _hdr(part: dict, name: str) -> str:
    for h in part.get("headers") or []:
        if h.get("name", "").lower() == name:
            return h.get("value", "")
    return ""


def list_parts(message_id: str, payload: dict) -> list[AttachmentInfo]:
    """Every named file part in a (possibly deeply nested) payload. A part is
    `inline` when it is a signature/embedded image (Content-ID, disposition
    inline) rather than something the sender attached."""
    out: list[AttachmentInfo] = []

    def walk(p: dict) -> None:
        name = (p.get("filename") or "").strip()
        body = p.get("body") or {}
        if name and (body.get("attachmentId") or body.get("data") is not None):
            disp = _hdr(p, "content-disposition").lower()
            inline = bool(_hdr(p, "content-id")) and not disp.startswith("attachment")
            out.append(AttachmentInfo(
                message_id, body.get("attachmentId") or "", name,
                p.get("mimeType") or "application/octet-stream", int(body.get("size") or 0),
                inline, None if body.get("attachmentId") else body.get("data")))
        for c in p.get("parts") or []:
            walk(c)

    walk(payload or {})
    return out


def real(infos: list[AttachmentInfo]) -> list[AttachmentInfo]:
    return [a for a in infos if not a.inline]


def safe_name(name: str) -> str:
    n = re.split(r"[\\/]", name or "")[-1]
    n = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]", "", n).strip().lstrip(".").rstrip(". ")
    if len(n) > 120:
        stem, dot, ext = n.rpartition(".")
        n = (stem[:100] + dot + ext[:15]) if dot and len(ext) <= 15 else n[:120]
    return n or "attachment"


def _create_unique(dest: Path, name: str) -> tuple[Path, int, bool]:
    """Exclusively create `name` (or `name (1)`, `name (2)`…) in dest."""
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    n = 0
    while True:
        cand = dest / (name if n == 0 else f"{stem} ({n}){dot}{ext}")
        try:
            return cand, os.open(cand, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), n > 0
        except FileExistsError:
            n += 1


def _decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def fetch_attachment(client, message_id: str, attachment_id: str, dest_dir, *,
                     filename: str | None = None, max_bytes: int = MAX_DOWNLOAD) -> Saved:
    """Download one attachment into `dest_dir` (created if missing). Never
    overwrites: an existing name gets " (1)", " (2)"… Raises TooLarge (before
    downloading when the declared size is over `max_bytes`) or AttachmentError."""
    info = next((a for a in client.attachments(message_id)
                 if (attachment_id and a.attachment_id == attachment_id)
                 or (not attachment_id and a.filename == filename)), None)
    if info is None:
        raise AttachmentError("That attachment isn't on the email any more.")
    if info.size > max_bytes:
        raise TooLarge(f"{info.filename} is {human_size(info.size)}, over the "
                       f"{human_size(max_bytes)} limit, so I didn't download it.")
    data = _decode(info.embedded) if info.embedded is not None else client.attachment_bytes(
        message_id, info.attachment_id)
    if len(data) > max_bytes:
        raise TooLarge(f"{info.filename} is {human_size(len(data))}, over the "
                       f"{human_size(max_bytes)} limit, so I didn't keep it.")
    dest = Path(os.path.expanduser(str(dest_dir)))
    dest.mkdir(parents=True, exist_ok=True)
    name = safe_name(filename or info.filename)
    path, fd, renamed = _create_unique(dest, name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return Saved(path, len(data), info.filename, renamed, risk(info.filename),
                 max(info.size, len(data)) > LARGE)


# --- outgoing -----------------------------------------------------------------
@dataclass(frozen=True)
class OutFile:
    path: str
    name: str
    mime: str
    size: int
    sha256: str

    @classmethod
    def from_path(cls, path: Path) -> "OutFile":
        data = path.read_bytes()
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return cls(str(path), path.name, mime, len(data), hashlib.sha256(data).hexdigest())

    def read(self) -> bytes:
        """The bytes, only if the file is still exactly what the user was shown."""
        try:
            data = Path(self.path).read_bytes()
        except OSError as e:
            raise AttachmentError(f"I can't read {self.name} any more ({e.strerror or e}).") from e
        if len(data) != self.size or hashlib.sha256(data).hexdigest() != self.sha256:
            raise AttachmentError(f"{self.name} changed after it was shown to you, so I didn't send it.")
        return data


def check_total(files: list[OutFile]) -> str | None:
    total = sum(f.size for f in files)
    if total > MAX_SEND_TOTAL:
        return (f"Those files are {human_size(total)} together; Gmail only sends up to "
                f"{human_size(MAX_SEND_TOTAL)}. Upload to Google Drive and share the link instead.")
    return None
