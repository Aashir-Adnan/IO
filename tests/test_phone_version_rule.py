"""versionCode only goes up: phone/tool/version_check.py + the pin check in
packaging/stage_phone_apk.py (Android refuses a non-higher versionCode, and the
phone's "Update available" compares it)."""
import importlib.util
import json
import zipfile
from pathlib import Path

import pytest

from tests.test_phone_update import axml

ROOT = Path(__file__).resolve().parents[1]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


vc = _load("version_check", "phone/tool/version_check.py")
sp = _load("stage_phone_apk", "packaging/stage_phone_apk.py")

PUB = "name: x\nversion: 0.1.0+7\n"


def test_pubspec_must_exceed_the_pinned_code():
    assert vc.check_pubspec(PUB, json.dumps({"versionCode": 6})) is None
    assert "not higher" in vc.check_pubspec(PUB, json.dumps({"versionCode": 7}))
    assert "not higher" in vc.check_pubspec(PUB, json.dumps({"versionCode": 9}))
    assert vc.check_pubspec(PUB, "{}") is None            # nothing pinned yet
    # an APK is pinned but the fields are missing: fail loudly, never pass
    assert "no integer versionCode" in vc.check_pubspec(PUB, json.dumps({"url": "u", "sha256": "h"}))


def test_the_repo_pin_records_its_apk_version():
    d = json.loads((ROOT / "packaging" / "phone_apk.json").read_text())
    assert isinstance(d["versionCode"], int) and d["versionName"]


def test_apk_must_match_pubspec():
    assert vc.check_apk(PUB, "{}", "0.1.0", 7) is None
    assert "pubspec says" in vc.check_apk(PUB, "{}", "0.1.0", 6)


def test_pubspec_without_a_build_number_is_refused():
    with pytest.raises(SystemExit):
        vc.pubspec_version("version: 1.0.0\n")


def test_the_repo_pubspec_is_not_behind_its_pin():
    pub = (ROOT / "phone" / "pubspec.yaml").read_text()
    pinned = vc.pinned_code((ROOT / "packaging" / "phone_apk.json").read_text())
    _n, code = vc.pubspec_version(pub)
    assert pinned is None or code >= pinned


def _apk(tmp_path, code, name):
    p = tmp_path / "a.apk"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("AndroidManifest.xml", axml(code, name))
    return p


def test_stager_rejects_an_apk_that_is_not_what_the_pin_says(tmp_path):
    apk = _apk(tmp_path, 7, "0.1.0")
    sp.stage(tmp_path / "ok", apk=apk, pin=None, version="0.1.0",
             pin_doc={"versionCode": 7, "versionName": "0.1.0"})
    with pytest.raises(SystemExit):
        sp.stage(tmp_path / "bad", apk=apk, pin=None, version="0.1.0",
                 pin_doc={"versionCode": 8, "versionName": "0.1.0"})
    # an APK pinned with no versionCode is refused; an empty pin is not a pin
    with pytest.raises(SystemExit):
        sp.stage(tmp_path / "old", apk=apk, pin=None, version="0.1.0", pin_doc={"url": "x"})
    sp.stage(tmp_path / "none", apk=apk, pin=None, version="0.1.0", pin_doc={})
