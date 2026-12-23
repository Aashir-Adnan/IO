"""Read versionName / versionCode out of an APK's binary AndroidManifest.xml.

Deterministic, stdlib only (zipfile + struct), no Android SDK needed — so the
desktop can say which phone version it carries straight from the bundled file
and the answer can never drift from the APK itself (a hand-typed number in a
sidecar could). Only the `<manifest>` element's two attributes are read.
"""
from __future__ import annotations

import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path

_RES_STRING_POOL, _RES_XML_START, _RES_XML_RESMAP, _RES_XML_START_ELEMENT = 0x0001, 0x0003, 0x0180, 0x0102
_ATTR_VERSION_CODE, _ATTR_VERSION_NAME = 0x0101021B, 0x0101021C
_T_STRING, _T_INT_DEC, _T_INT_HEX = 0x03, 0x10, 0x11
_MAX_MANIFEST = 4 << 20


class ApkInfoError(ValueError):
    pass


@dataclass(frozen=True)
class ApkVersion:
    version_name: str
    version_code: int


def _pool(b: bytes, off: int) -> list[str]:
    _t, hdr, _size, count, _styles, flags, strings_start, _ss = struct.unpack_from("<HHIIIIII", b, off)
    utf8 = bool(flags & 0x100)
    offs = struct.unpack_from(f"<{count}I", b, off + hdr)
    out = []
    for o in offs:
        p = off + strings_start + o
        if utf8:
            n = b[p]; p += 1 + (1 if n & 0x80 else 0)          # char length (unused)
            n = b[p]; p += 1
            if n & 0x80:
                n = ((n & 0x7F) << 8) | b[p]; p += 1
            out.append(b[p:p + n].decode("utf-8", "replace"))
        else:
            n = struct.unpack_from("<H", b, p)[0]; p += 2
            if n & 0x8000:
                n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", b, p)[0]; p += 2
            out.append(b[p:p + 2 * n].decode("utf-16-le", "replace"))
    return out


def parse_manifest(b: bytes) -> ApkVersion:
    """Binary AndroidManifest.xml bytes -> ApkVersion. Raises ApkInfoError."""
    try:
        if struct.unpack_from("<H", b, 0)[0] != _RES_XML_START:
            raise ApkInfoError("not binary XML")
        strings: list[str] = []
        resmap: list[int] = []
        off = struct.unpack_from("<H", b, 2)[0]
        while off + 8 <= len(b):
            t, hdr, size = struct.unpack_from("<HHI", b, off)
            if size < 8:
                break
            if t == _RES_STRING_POOL:
                strings = _pool(b, off)
            elif t == _RES_XML_RESMAP:
                n = (size - hdr) // 4
                resmap = list(struct.unpack_from(f"<{n}I", b, off + hdr))
            elif t == _RES_XML_START_ELEMENT:
                base = off + 16
                _ns, name, _astart, asize, acount = struct.unpack_from("<IIHHH", b, base)
                if strings[name] != "manifest":
                    raise ApkInfoError("first element is not <manifest>")
                code, vname = None, None
                for i in range(acount):
                    a = base + 20 + i * asize
                    _ans, aname, raw, _sz, _r0, dtype, data = struct.unpack_from("<IIIHBBI", b, a)
                    rid = resmap[aname] if aname < len(resmap) else 0
                    key = rid if rid else strings[aname]
                    if key in (_ATTR_VERSION_CODE, "versionCode") and dtype in (_T_INT_DEC, _T_INT_HEX):
                        code = data
                    elif key in (_ATTR_VERSION_NAME, "versionName"):
                        vname = strings[raw] if raw != 0xFFFFFFFF else (
                            strings[data] if dtype == _T_STRING else None)
                if code is None or vname is None:
                    raise ApkInfoError("manifest has no versionCode/versionName")
                return ApkVersion(vname, code)
            off += size
    except (struct.error, IndexError) as e:
        raise ApkInfoError(f"damaged manifest: {e}") from None
    raise ApkInfoError("no <manifest> element")


def read_apk_version(apk: Path) -> ApkVersion:
    """Version of the APK at `apk`. Raises ApkInfoError on anything odd."""
    try:
        with zipfile.ZipFile(apk) as z:
            info = z.getinfo("AndroidManifest.xml")
            if info.file_size > _MAX_MANIFEST:
                raise ApkInfoError("manifest too large")
            return parse_manifest(z.read(info))
    except (OSError, KeyError, zipfile.BadZipFile) as e:
        raise ApkInfoError(f"unreadable APK: {e}") from None
