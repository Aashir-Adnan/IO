"""The signed phone APK rides inside IO's installers (packaging/stage_phone_apk.py)."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("stage_phone_apk", ROOT / "packaging" / "stage_phone_apk.py")
sp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sp)

DATA = b"signed-apk-bytes" * 50
SHA = hashlib.sha256(DATA).hexdigest()


def _apk(tmp_path, data=DATA):
    p = tmp_path / "IO.apk"
    p.write_bytes(data)
    return p


def test_stages_apk_and_manifest_the_desktop_will_verify(tmp_path):
    out = tmp_path / "phone-app"
    assert sp.stage(out, apk=_apk(tmp_path), pin=None, version="0.1.5") is True
    meta = json.loads((out / "io-phone.json").read_text())
    assert meta == {"version": "0.1.5", "size": len(DATA), "sha256": SHA}
    assert (out / "io-phone.apk").read_bytes() == DATA
    # ...and the desktop's own check accepts exactly what the stager wrote
    from io_assistant.service import phone_app
    assert phone_app.check_apk(out).ok


def test_a_pinned_hash_must_match(tmp_path):
    with pytest.raises(SystemExit, match="SHA-256"):
        sp.stage(tmp_path / "o", apk=_apk(tmp_path), pin="0" * 64, version="1")
    assert not (tmp_path / "o" / "io-phone.apk").exists()
    assert sp.stage(tmp_path / "o2", apk=_apk(tmp_path), pin=SHA, version="1")


def test_no_apk_is_a_warning_unless_required(tmp_path):
    assert sp.stage(tmp_path / "o", apk=None, pin=None, version="1") is False
    assert not (tmp_path / "o").exists()
    with pytest.raises(SystemExit, match="required"):
        sp.stage(tmp_path / "o", apk=None, pin=None, version="1", required=True)


def test_download_is_checked_against_the_pin(tmp_path):
    f = tmp_path / "dl.apk"
    f.write_bytes(DATA)
    got = sp.fetch(f.as_uri(), SHA, tmp_path / "work")
    assert got.read_bytes() == DATA
    with pytest.raises(SystemExit, match="SHA-256"):
        sp.fetch(f.as_uri(), "1" * 64, tmp_path / "work2")


def test_pin_file_is_json_with_url_and_sha(tmp_path):
    pin = json.loads((ROOT / "packaging" / "phone_apk.json").read_text())
    assert set(pin) >= {"url", "sha256"}


def test_the_apk_dir_is_ignored_by_git_and_never_the_key():
    ig = (ROOT / ".gitignore").read_text()
    assert "/phone-app/" in ig and "/packaging/phone/" in ig
    assert "*.jks" in ig and "key.properties" in ig


def test_installers_and_spec_call_the_stager():
    assert "stage_phone_apk.py" in (ROOT / "packaging" / "linux" / "build.sh").read_text()
    assert "stage_phone_apk.py" in (ROOT / "packaging" / "windows" / "stage.ps1").read_text()
    assert "phone-app" in (ROOT / "packaging" / "io.spec").read_text()
    wf = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    assert "IO_REQUIRE_PHONE_APK" in wf and "KEYSTORE" not in wf.upper().replace("NO KEYSTORE", "")
