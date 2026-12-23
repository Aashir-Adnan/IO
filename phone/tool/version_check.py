#!/usr/bin/env python3
"""Guard the phone's monotonically increasing versionCode (stdlib only).

    python3 phone/tool/version_check.py pubspec             # before building
    python3 phone/tool/version_check.py apk <file.apk>      # after building

Android installs an update over an installed build only if its versionCode is
higher and the signing key is the same; the phone's "Update available" compares
versionCode too. So every APK you hand out needs a higher `+N` in
phone/pubspec.yaml than the one pinned in packaging/phone_apk.json.

  pubspec  fails unless N > pinned versionCode (when one is recorded)
  apk      reads versionName/versionCode from the built APK itself and fails
           unless they equal pubspec and N > pinned; prints the lines to paste
           into packaging/phone_apk.json once the APK is uploaded.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PUBSPEC = ROOT / "phone" / "pubspec.yaml"
PIN = ROOT / "packaging" / "phone_apk.json"


def pubspec_version(text: str) -> tuple[str, int]:
    m = re.search(r"^version:\s*([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.]+)?)\+([0-9]+)\s*$", text, re.M)
    if not m:
        raise SystemExit("version_check: phone/pubspec.yaml needs `version: X.Y.Z+N` (N = versionCode)")
    return m.group(1), int(m.group(2))


def pinned_code(pin_text: str) -> int | None:
    try:
        v = json.loads(pin_text).get("versionCode")
    except ValueError:
        return None
    return v if isinstance(v, int) else None


def _is_pinned(pin_text: str) -> bool:
    try:
        d = json.loads(pin_text)
    except ValueError:
        return False
    return bool(d.get("url") or d.get("sha256"))


def check_pubspec(pubspec_text: str, pin_text: str) -> str | None:
    """None when fine, else the reason."""
    _name, code = pubspec_version(pubspec_text)
    pinned = pinned_code(pin_text)
    if pinned is None and _is_pinned(pin_text):
        return ("packaging/phone_apk.json pins an APK but has no integer versionCode/versionName: "
                "read them with `version_check.py apk <the pinned apk>` and add them.")
    if pinned is not None and code <= pinned:
        return (f"pubspec versionCode +{code} is not higher than the pinned APK's ({pinned}). "
                f"Bump `version:` in phone/pubspec.yaml (e.g. +{pinned + 1}) before building a release.")
    return None


def check_apk(pubspec_text: str, pin_text: str, name: str, code: int) -> str | None:
    pname, pcode = pubspec_version(pubspec_text)
    if (name, code) != (pname, pcode):
        return f"the APK says {name}+{code} but pubspec says {pname}+{pcode}: build from a clean tree."
    return check_pubspec(pubspec_text, pin_text)


def _apk_info():
    p = ROOT / "io_assistant" / "service" / "apk_info.py"
    spec = importlib.util.spec_from_file_location("apk_info", p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def main(argv: list[str]) -> int:
    pub = PUBSPEC.read_text()
    pin = PIN.read_text() if PIN.exists() else "{}"
    if argv[:1] == ["pubspec"]:
        err = check_pubspec(pub, pin)
    elif argv[:1] == ["apk"] and len(argv) == 2:
        v = _apk_info().read_apk_version(Path(argv[1]))
        err = check_apk(pub, pin, v.version_name, v.version_code)
        if err is None:
            print(f'  paste into packaging/phone_apk.json:\n    "versionName": "{v.version_name}",\n'
                  f'    "versionCode": {v.version_code},')
    else:
        print(__doc__)
        return 2
    if err:
        print(f"version_check: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
