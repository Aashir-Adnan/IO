"""Text vs binary by CONTENT, and encoding / line-ending preservation.

Deterministic, no model. A file is text if its bytes look like text (valid
UTF-8, a UTF-16 BOM, or few control bytes), whatever its name: code, config,
logs, `.env`, dotfiles and extension-less files all qualify. The model sees
`\\n`-normalised text; `encode_text` restores the file's own encoding, BOM and
line endings on the way back, so an edit never rewrites bytes it didn't touch.
"""
from __future__ import annotations

from dataclasses import dataclass

__all__ = ["TextInfo", "detect", "sniff_is_text", "decode_text", "encode_text"]

_MAGIC = (b"\x89PNG", b"%PDF-", b"PK\x03\x04", b"PK\x05\x06", b"\x7fELF",
          b"\x1f\x8b", b"\xff\xd8\xff", b"\xca\xfe\xba\xbe",
          b"7z\xbc\xaf", b"Rar!", b"SQLite format 3\x00", b"\xd0\xcf\x11\xe0")
_SAMPLE = 16384
_BAD_CTRL = frozenset(range(0, 32)) - {9, 10, 12, 13, 27, 8}
_UTF16 = ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"))


@dataclass(frozen=True)
class TextInfo:
    encoding: str          # utf-8 | utf-16-le | utf-16-be | latin-1
    bom: bool
    newline: str           # lf | crlf | cr | mixed
    is_text: bool = True


def _newline_style(s: str) -> str:
    crlf = s.count("\r\n")
    lf = s.count("\n") - crlf
    cr = s.count("\r") - crlf
    kinds = [k for k, n in (("crlf", crlf), ("lf", lf), ("cr", cr)) if n]
    return kinds[0] if len(kinds) == 1 else ("mixed" if kinds else "lf")


def _ctrl_ratio(sample: bytes) -> float:
    return sum(1 for b in sample if b in _BAD_CTRL) / max(1, len(sample))


def _utf8_ok(raw: bytes) -> bool:
    try:
        raw.decode("utf-8")
        return True
    except UnicodeDecodeError as e:
        # a multi-byte char cut by the sample boundary is not corruption
        return e.start >= len(raw) - 3 and len(raw) >= _SAMPLE


def detect(raw: bytes) -> TextInfo:
    for bom, enc in _UTF16:
        if raw.startswith(bom):
            body = raw[2:]
            try:
                s = body.decode(enc)
            except UnicodeDecodeError:
                return TextInfo("utf-8", False, "lf", False)
            return TextInfo(enc, True, _newline_style(s))
    bom8 = raw.startswith(b"\xef\xbb\xbf")
    body = raw[3:] if bom8 else raw
    head = body[:_SAMPLE]
    if not raw:
        return TextInfo("utf-8", False, "lf")
    if body[:8] and any(body.startswith(m) for m in _MAGIC) and not bom8:
        return TextInfo("utf-8", False, "lf", False)
    if b"\x00" in head or _ctrl_ratio(head) > 0.02:
        return TextInfo("utf-8", False, "lf", False)
    if _utf8_ok(head):
        try:
            return TextInfo("utf-8", bom8, _newline_style(body.decode("utf-8")))
        except UnicodeDecodeError:
            if _utf8_ok(body):
                return TextInfo("utf-8", bom8, "lf")
            # sample was fine but the tail is not: fall through to latin-1
    return TextInfo("latin-1", False, _newline_style(body.decode("latin-1")))


def sniff_is_text(raw: bytes) -> bool:
    return detect(raw).is_text


def decode_text(raw: bytes, info: TextInfo | None = None) -> str:
    info = info or detect(raw)
    if info.encoding.startswith("utf-16"):
        s = raw[2:].decode(info.encoding)
    elif info.encoding == "utf-8":
        s = raw.decode("utf-8-sig" if info.bom else "utf-8")
    else:
        s = raw.decode("latin-1")
    if info.newline in ("crlf", "cr"):
        s = s.replace("\r\n", "\n").replace("\r", "\n")
    return s


def encode_text(text: str, info: TextInfo) -> bytes:
    if info.newline == "crlf":
        text = text.replace("\n", "\r\n")
    elif info.newline == "cr":
        text = text.replace("\n", "\r")
    if info.encoding.startswith("utf-16"):
        return (b"\xff\xfe" if info.encoding == "utf-16-le" else b"\xfe\xff") + text.encode(info.encoding)
    if info.encoding == "latin-1":
        try:
            return text.encode("latin-1")
        except UnicodeEncodeError:
            return text.encode("utf-8")          # new characters need Unicode
    return (b"\xef\xbb\xbf" if info.bom else b"") + text.encode("utf-8")
