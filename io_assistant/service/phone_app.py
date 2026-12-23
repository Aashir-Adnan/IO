"""The phone app's APK, served by IO itself to the user's own phone.

All deterministic — no model call:
- the signed APK lives in `<install root>/phone-app/io-phone.apk`, with a
  sidecar `io-phone.json` ({version, size, sha256}) written when the installer
  was staged (packaging/stage_phone_apk.py);
- before it is ever served, its SHA-256 is recomputed and compared to the
  sidecar: a missing file, a missing/odd sidecar or a different hash means it
  is refused (and the page says why);
- the page is a static HTML string; every dynamic value is escaped.
"""
from __future__ import annotations

import hashlib
import html
import json
from dataclasses import dataclass
from pathlib import Path

APK_NAME = "io-phone.apk"
META_NAME = "io-phone.json"
RELEASES_URL = "https://github.com/Aashir-Adnan/IO/releases"

_cache: dict[tuple, str] = {}


def default_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "phone-app"


@dataclass(frozen=True)
class ApkStatus:
    ok: bool
    reason: str = ""            # "" | "missing" | "no_manifest" | "mismatch"
    path: Path | None = None
    version: str = ""
    size: int = 0


def _sha256(p: Path) -> str:
    key = (str(p), p.stat().st_mtime_ns, p.stat().st_size)
    if key not in _cache:
        h = hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        _cache.clear()
        _cache[key] = h.hexdigest()
    return _cache[key]


def apk_sha256(p: Path) -> str:
    return _sha256(Path(p))


def check_apk(d: Path) -> ApkStatus:
    apk = Path(d) / APK_NAME
    if not apk.is_file():
        return ApkStatus(False, "missing")
    try:
        meta = json.loads((Path(d) / META_NAME).read_text())
        want = str(meta["sha256"]).lower()
        version = str(meta.get("version", ""))
    except (OSError, ValueError, KeyError, TypeError):
        return ApkStatus(False, "no_manifest")
    if len(want) != 64 or _sha256(apk) != want:
        return ApkStatus(False, "mismatch")
    return ApkStatus(True, "", apk, version, apk.stat().st_size)


REASONS = {
    "missing": "This IO has no phone app bundled (a development checkout): build the phone app first "
               "(phone/tool/build_release.sh), or get it from the releases page.",
    "no_manifest": "The bundled phone app has no checksum record, so IO won't hand it out.",
    "mismatch": "The bundled phone app failed its checksum, so IO won't hand it out. "
                "Reinstall IO, or get the app from the releases page.",
}

_CSS = ("body{font:16px/1.5 system-ui,sans-serif;max-width:34rem;margin:0 auto;padding:1.5rem;"
        "background:#14131c;color:#eceaf5}a.b{display:block;text-align:center;padding:.9rem;"
        "margin:1rem 0;border-radius:.7rem;background:#9184d9;color:#fff;text-decoration:none;"
        "font-weight:600}a.s{background:#2b2940}small,li{color:#b9b5cf}a{color:#b6abff}")


def _doc(title: str, body: str) -> str:
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta name="referrer" content="no-referrer"><meta name="robots" content="noindex">'
            f'<title>{html.escape(title)}</title><style>{_CSS}</style></head><body>{body}</body></html>')


def expired_page() -> str:
    """Says nothing about IO beyond what to do next: no address, token or file name."""
    return _doc("IO phone app", "<h1>This link has expired</h1>"
                "<p>On your desktop, open IO &rarr; Settings &rarr; Pair phone and show a new QR, "
                "then scan it again.</p>"
                f'<p><small>Already installed the app, or can\'t reach your desktop yet? '
                f'<a href="{RELEASES_URL}">Get the phone app</a> from the releases page.</small></p>')


def page(*, status: ApkStatus, code: str, pair_link: str) -> str:
    c = html.escape(code, quote=True)
    if status.ok:
        mb = status.size / 1e6
        get = (f'<h2>1. Get the app</h2><a class="b" href="/phone/io.apk?code={c}">'
               f'Download IO for Android ({mb:.0f} MB)</a>'
               "<p>Your phone will ask once to allow installs from this source (your browser, "
               "\"Install unknown apps\"). Allow it, open the downloaded file, and tap Install. "
               "The app comes from your own computer, not the internet.</p>")
    else:
        get = (f'<h2>1. Get the app</h2><p>{html.escape(REASONS[status.reason])}</p>'
               f'<a class="b s" href="{RELEASES_URL}">Get the phone app (releases page)</a>')
    pair = (f'<h2>2. Pair it</h2><p>With the app installed, tap below to connect it to this '
            f'computer. Nothing to type.</p><a class="b" href="{html.escape(pair_link, quote=True)}">'
            f'Pair now</a><p><small>Or open the app and scan the code on your desktop.</small></p>')
    return _doc("IO phone app", f"<h1>IO on your phone</h1>{get}{pair}")
