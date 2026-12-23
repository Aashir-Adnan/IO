"""GET /phone/version + /phone/app.apk: the paired phone asks its desktop which
phone build it carries and downloads it over the bearer-token link (local-first
case 11). Version comes from the bundled APK itself; no network, no model."""
import hashlib
import json
import struct
import zipfile

from fastapi.testclient import TestClient

from io_assistant.service import apk_info
from io_assistant.service.app import create_app

REMOTE = dict(base_url="http://100.101.102.103:8765", client=("100.64.0.9", 50123))
AUTH = {"Authorization": "Bearer s3cret"}
RID_CODE, RID_NAME = 0x0101021B, 0x0101021C


def _utf16(s):
    return struct.pack("<H", len(s)) + s.encode("utf-16-le") + b"\0\0"


def _utf8(s):
    b = s.encode()
    return bytes([len(s), len(b)]) + b + b"\0"


def axml(code: int, name: str, *, utf8=False, name_as_raw=True) -> bytes:
    """A minimal binary AndroidManifest.xml: <manifest versionCode versionName>."""
    strs = ["versionCode", "versionName", "manifest", name]
    enc = _utf8 if utf8 else _utf16
    blobs, offs, o = [], [], 0
    for s in strs:
        e = enc(s); offs.append(o); blobs.append(e); o += len(e)
    data = b"".join(blobs)
    data += b"\0" * (-len(data) % 4)
    hdr = 28 + 4 * len(strs)
    pool = struct.pack("<HHIIIIII", 1, 28, hdr + len(data), len(strs), 0,
                       0x100 if utf8 else 0, hdr, 0) + struct.pack(f"<{len(strs)}I", *offs) + data
    resmap = struct.pack("<HHI", 0x180, 8, 8 + 8) + struct.pack("<II", RID_CODE, RID_NAME)
    attr_code = struct.pack("<IIIHBBI", 0xFFFFFFFF, 0, 0xFFFFFFFF, 8, 0, 0x10, code)
    attr_name = struct.pack("<IIIHBBI", 0xFFFFFFFF, 1, 3 if name_as_raw else 0xFFFFFFFF, 8, 0,
                            0x03, 3)
    el = (struct.pack("<HHIII", 0x102, 16, 16 + 20 + 40, 1, 0xFFFFFFFF)
          + struct.pack("<IIHHHHHH", 0xFFFFFFFF, 2, 20, 20, 2, 0, 0, 0) + attr_code + attr_name)
    body = pool + resmap + el
    return struct.pack("<HHI", 3, 8, 8 + len(body)) + body


def make_apk(path, code=7, name="1.2.3", **kw):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("AndroidManifest.xml", axml(code, name, **kw))
        z.writestr("classes.dex", b"dex" * 1000)


def _stage(d, code=7, name="1.2.3"):
    d.mkdir(parents=True, exist_ok=True)
    make_apk(d / "io-phone.apk", code, name)
    raw = (d / "io-phone.apk").read_bytes()
    (d / "io-phone.json").write_text(json.dumps(
        {"version": "0.1.0", "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}))
    return raw


def _app(config, tmp_path):
    config.service.remote_token = "s3cret"
    app = create_app(config, orchestrator=object(), engine=object(),
                     conversations=object(), voice=object())
    app.state.phone_dir = tmp_path / "phone-app"
    return app


# ---- the manifest reader ----------------------------------------------------

def test_reads_version_from_utf16_and_utf8_pools():
    for u8 in (False, True):
        v = apk_info.parse_manifest(axml(42, "0.9.1-rc2", utf8=u8))
        assert (v.version_name, v.version_code) == ("0.9.1-rc2", 42)


def test_damaged_or_foreign_manifest_raises():
    import pytest

    for bad in (b"", b"not xml at all", axml(1, "x")[:60]):
        with pytest.raises(apk_info.ApkInfoError):
            apk_info.parse_manifest(bad)


def test_read_apk_version_rejects_non_zip(tmp_path):
    import pytest

    (tmp_path / "a.apk").write_bytes(b"nope")
    with pytest.raises(apk_info.ApkInfoError):
        apk_info.read_apk_version(tmp_path / "a.apk")


# ---- the routes ---------------------------------------------------------------

def test_version_needs_the_bearer_token(config, tmp_path):
    _stage(tmp_path / "phone-app")
    with TestClient(_app(config, tmp_path), **REMOTE) as c:
        assert c.get("/phone/version").status_code == 401
        assert c.get("/phone/version", headers={"Authorization": "Bearer nope"}).status_code == 401
        assert c.get("/phone/app.apk").status_code == 401


def test_version_reports_the_bundled_apk(config, tmp_path):
    raw = _stage(tmp_path / "phone-app", code=9, name="0.1.0-rc6")
    with TestClient(_app(config, tmp_path), **REMOTE) as c:
        r = c.get("/phone/version", headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"versionName": "0.1.0-rc6", "versionCode": 9, "size": len(raw),
                        "sha256": hashlib.sha256(raw).hexdigest(), "path": "/phone/app.apk"}
    assert r.headers["cache-control"] == "no-store"


def test_version_absent_without_a_bundled_apk(config, tmp_path):
    with TestClient(_app(config, tmp_path), **REMOTE) as c:
        assert c.get("/phone/version", headers=AUTH).status_code == 404
        assert c.get("/phone/app.apk", headers=AUTH).status_code == 404


def test_version_absent_when_checksum_record_disagrees(config, tmp_path):
    d = tmp_path / "phone-app"
    _stage(d)
    (d / "io-phone.apk").write_bytes(b"tampered")
    with TestClient(_app(config, tmp_path), **REMOTE) as c:
        assert c.get("/phone/version", headers=AUTH).status_code == 404
        assert c.get("/phone/app.apk", headers=AUTH).status_code == 404


def test_version_absent_when_apk_manifest_unreadable(config, tmp_path):
    d = tmp_path / "phone-app"
    d.mkdir()
    raw = b"PK\x03\x04 not a zip" * 50
    (d / "io-phone.apk").write_bytes(raw)
    (d / "io-phone.json").write_text(json.dumps({"sha256": hashlib.sha256(raw).hexdigest()}))
    with TestClient(_app(config, tmp_path), **REMOTE) as c:
        assert c.get("/phone/version", headers=AUTH).status_code == 404


def test_download_streams_the_exact_bytes_with_a_token(config, tmp_path):
    raw = _stage(tmp_path / "phone-app")
    with TestClient(_app(config, tmp_path), **REMOTE) as c:
        r = c.get("/phone/app.apk", headers=AUTH)
        part = c.get("/phone/app.apk", headers={**AUTH, "Range": "bytes=10-19"})
    assert r.status_code == 200 and r.content == raw
    assert r.headers["content-type"] == "application/vnd.android.package-archive"
    assert part.status_code == 206 and part.content == raw[10:20]


def test_the_one_time_pairing_code_is_not_a_credential_here(config, tmp_path):
    _stage(tmp_path / "phone-app")
    app = _app(config, tmp_path)
    app.state.pair_code, app.state.pair_open, app.state.pair_shown_at = "abc", True, 10**12
    with TestClient(app, **REMOTE) as c:
        assert c.get("/phone/version?code=abc").status_code == 401
        assert c.get("/phone/app.apk?code=abc").status_code == 401
