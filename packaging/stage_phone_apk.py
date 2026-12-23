"""Put the signed phone APK + its checksum record into an installer's payload.

    python packaging/stage_phone_apk.py <dest_dir> [--apk FILE] [--version V] [--require]

Writes <dest_dir>/io-phone.apk and io-phone.json ({version, size, sha256}); IO's
desktop recomputes the hash before it ever serves the file
(io_assistant/service/phone_app.py). Source of the APK, first that exists:
  1. --apk FILE, or $IO_PHONE_APK     (a local build; what a developer uses)
  2. packaging/phone/IO-android.apk   (git-ignored staging folder)
  3. packaging/phone_apk.json {url, sha256}: downloaded, hash-pinned (what CI uses)
When the JSON pins a sha256 every source must match it. CI cannot sign, and the
keystore is never in CI or GitHub secrets. With no APK: a warning and exit 0,
unless --require / $IO_REQUIRE_PHONE_APK=1 (tag builds). Stdlib only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL_APK = ROOT / "packaging" / "phone" / "IO-android.apk"
PIN_FILE = ROOT / "packaging" / "phone_apk.json"


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(url: str, want: str, work: Path) -> Path:
    work.mkdir(parents=True, exist_ok=True)
    dest = work / "IO-android.apk"
    with urllib.request.urlopen(url, timeout=120) as r, dest.open("wb") as f:   # noqa: S310 - pinned by hash
        shutil.copyfileobj(r, f)
    if want and sha256(dest) != want:
        dest.unlink()
        raise SystemExit(f"stage_phone_apk: downloaded APK does not match the pinned SHA-256 ({url})")
    return dest


def _check_pinned_version(apk: Path, pin_doc: dict | None) -> None:
    """If packaging/phone_apk.json records versionCode/versionName, the APK must
    really carry them (a mistyped pin would make phones offer a non-update)."""
    if not pin_doc:
        return
    if not isinstance(pin_doc.get("versionCode"), int):
        if pin_doc.get("url") or pin_doc.get("sha256"):
            raise SystemExit("stage_phone_apk: packaging/phone_apk.json pins an APK but has no integer "
                             "versionCode (phones could be offered a non-update); add versionCode/versionName")
        return
    import importlib.util

    spec = importlib.util.spec_from_file_location("apk_info", ROOT / "io_assistant" / "service" / "apk_info.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    got = mod.read_apk_version(apk)
    if got.version_code != pin_doc["versionCode"] or (
            pin_doc.get("versionName") and got.version_name != pin_doc["versionName"]):
        raise SystemExit(f"stage_phone_apk: {apk} is {got.version_name}+{got.version_code}, but "
                         f"packaging/phone_apk.json says {pin_doc.get('versionName')}+{pin_doc['versionCode']}")


def stage(dest: Path, *, apk: Path | None, pin: str | None, version: str, required: bool = False,
          pin_doc: dict | None = None) -> bool:
    if apk is None:
        if required:
            raise SystemExit("stage_phone_apk: a phone APK is required but none was found "
                             "(see packaging/stage_phone_apk.py)")
        print("stage_phone_apk: no phone APK: the installer ships without one", file=sys.stderr)
        return False
    got = sha256(apk)
    if pin and got != pin.lower():
        raise SystemExit(f"stage_phone_apk: {apk} does not match the pinned SHA-256")
    _check_pinned_version(apk, pin_doc)
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(apk, dest / "io-phone.apk")
    (dest / "io-phone.json").write_text(json.dumps(
        {"version": version, "size": apk.stat().st_size, "sha256": got}) + "\n")
    print(f"stage_phone_apk: {apk.stat().st_size / 1e6:.1f} MB, sha256 {got[:12]}...")
    return True


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dest", type=Path)
    ap.add_argument("--apk", type=Path, default=None)
    ap.add_argument("--version", default="")
    ap.add_argument("--require", action="store_true")
    a = ap.parse_args(argv)
    required = a.require or os.environ.get("IO_REQUIRE_PHONE_APK") == "1"
    pin = {}
    if PIN_FILE.exists():
        pin = json.loads(PIN_FILE.read_text())
    want = (pin.get("sha256") or "").lower() or None
    apk = a.apk or (Path(os.environ["IO_PHONE_APK"]) if os.environ.get("IO_PHONE_APK") else None)
    if apk is None and LOCAL_APK.is_file():
        apk = LOCAL_APK
    if apk is None and pin.get("url") and want:
        apk = fetch(pin["url"], want, ROOT / "build" / "phone-apk")
    if apk is not None and not apk.is_file():
        raise SystemExit(f"stage_phone_apk: {apk} not found")
    stage(a.dest, apk=apk, pin=want, version=a.version, required=required, pin_doc=pin)


if __name__ == "__main__":
    main(sys.argv[1:])
