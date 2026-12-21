"""The QR is a link: /phone (page) and /phone/io.apk, both gated by the
one-time code that Settings -> Pair phone mints on an explicit click."""
import hashlib
import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from io_assistant.service import phone_app
from io_assistant.service import pairing as p
from io_assistant.service.app import create_app

LOCAL = dict(base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50123))
REMOTE = dict(base_url="http://100.101.102.103:8765", client=("100.64.0.9", 50123))
APK = b"PK\x03\x04 not really an apk " * 100


def _stage(d, data=APK, sha=None, version="0.1.0"):
    d.mkdir(parents=True, exist_ok=True)
    (d / "io-phone.apk").write_bytes(data)
    (d / "io-phone.json").write_text(json.dumps({
        "version": version, "size": len(data),
        "sha256": sha or hashlib.sha256(data).hexdigest()}))


def _app(config, tmp_path, apk_dir=None):
    config.service.remote_token = "s3cret"
    config.service.remote_host = "100.101.102.103"
    app = create_app(config, orchestrator=object(), engine=object(),
                     conversations=object(), voice=object())
    app.state.local_config_path = tmp_path / "config.local.toml"
    app.state.ifaddrs = lambda: {"tailscale0": ["100.101.102.103"]}
    app.state.phone_dir = apk_dir or (tmp_path / "phone-app")
    return app


def _show(c):
    r = c.post("/pair/show", json={"address": "100.101.102.103"}).json()
    q = parse_qs(urlsplit(r["payload"]).query)
    return r, q["code"][0]


def test_qr_payload_is_a_plain_https_free_link_with_a_code(config, tmp_path):
    with TestClient(_app(config, tmp_path), **LOCAL) as c:
        r, code = _show(c)
    u = urlsplit(r["payload"])
    assert (u.scheme, u.netloc, u.path) == ("http", "100.101.102.103:8765", "/phone")
    assert len(code) >= 20 and code != "s3cret"
    assert "s3cret" not in r["payload"] and "s3cret" not in r["svg"]    # the token isn't in the QR
    assert r["svg"].startswith("<svg")


def test_page_with_the_right_code_offers_download_and_pair(config, tmp_path):
    _stage(tmp_path / "phone-app")
    app = _app(config, tmp_path)
    with TestClient(app, **LOCAL) as c, TestClient(app, **REMOTE) as phone:
        _, code = _show(c)
        r = phone.get("/phone", params={"code": code})        # no bearer: the code is the credential
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"
    assert f"/phone/io.apk?code={code}" in r.text
    assert "io-pair:v1?url=" in r.text and "s3cret" in r.text
    assert "unknown sources" in r.text.lower() or "install" in r.text.lower()


@pytest.mark.parametrize("code", ["", "nope", "x" * 40])
def test_wrong_or_missing_code_gets_a_plain_expired_page(config, tmp_path, code):
    _stage(tmp_path / "phone-app")
    app = _app(config, tmp_path)
    with TestClient(app, **LOCAL) as c, TestClient(app, **REMOTE) as phone:
        _show(c)
        r = phone.get("/phone", params={"code": code} if code else None)
        a = phone.get("/phone/io.apk", params={"code": code} if code else None)
    assert r.status_code == 403 and "show a new QR" in r.text
    assert "s3cret" not in r.text and "io-pair" not in r.text and ".apk" not in r.text
    assert a.status_code == 403 and a.content != APK


def test_expired_code_stops_both_routes(config, tmp_path):
    _stage(tmp_path / "phone-app")
    app = _app(config, tmp_path)
    with TestClient(app, **LOCAL) as c, TestClient(app, **REMOTE) as phone:
        _, code = _show(c)
        app.state.pair_shown_at -= p.PAIR_TTL_S + 1
        assert phone.get("/phone", params={"code": code}).status_code == 403
        assert phone.get("/phone/io.apk", params={"code": code}).status_code == 403


def test_closing_the_panel_or_rotating_kills_the_code(config, tmp_path):
    _stage(tmp_path / "phone-app")
    app = _app(config, tmp_path)
    with TestClient(app, **LOCAL) as c, TestClient(app, **REMOTE) as phone:
        _, code = _show(c)
        c.post("/pair/hide")
        assert phone.get("/phone", params={"code": code}).status_code == 403
        _, code = _show(c)
        assert phone.get("/phone", params={"code": code}).status_code == 200
        c.post("/pair/rotate")
        assert phone.get("/phone", params={"code": code}).status_code == 403


def test_code_is_dead_once_the_phone_has_paired(config, tmp_path):
    app = _app(config, tmp_path)
    with TestClient(app, **LOCAL) as c, TestClient(app, **REMOTE) as phone:
        _, code = _show(c)
        assert phone.get("/phone", params={"code": code}).status_code == 200
        phone.get("/", headers={"Authorization": "Bearer s3cret"})      # the app paired
        assert phone.get("/phone", params={"code": code}).status_code == 403


def test_a_new_show_replaces_the_old_code(config, tmp_path):
    app = _app(config, tmp_path)
    with TestClient(app, **LOCAL) as c, TestClient(app, **REMOTE) as phone:
        _, old = _show(c)
        _, new = _show(c)
        assert old != new
        assert phone.get("/phone", params={"code": old}).status_code == 403
        assert phone.get("/phone", params={"code": new}).status_code == 200


def test_apk_route_serves_the_verified_file(config, tmp_path):
    _stage(tmp_path / "phone-app")
    app = _app(config, tmp_path)
    with TestClient(app, **LOCAL) as c, TestClient(app, **REMOTE) as phone:
        _, code = _show(c)
        r = phone.get("/phone/io.apk", params={"code": code})
    assert r.status_code == 200 and r.content == APK
    assert r.headers["content-type"] == "application/vnd.android.package-archive"
    assert "attachment" in r.headers["content-disposition"]


def test_apk_missing_says_build_it_and_keeps_the_release_link(config, tmp_path):
    app = _app(config, tmp_path)                       # nothing staged: a dev checkout
    with TestClient(app, **LOCAL) as c, TestClient(app, **REMOTE) as phone:
        _, code = _show(c)
        page = phone.get("/phone", params={"code": code})
        apk = phone.get("/phone/io.apk", params={"code": code})
    assert page.status_code == 200 and "build the phone app first" in page.text
    assert f"/phone/io.apk?code={code}" not in page.text
    assert "github.com/Aashir-Adnan/IO/releases" in page.text
    assert "io-pair:v1" in page.text                   # pairing still works for an installed app
    assert apk.status_code == 404


def test_apk_that_fails_its_checksum_is_refused_with_a_reason(config, tmp_path):
    _stage(tmp_path / "phone-app", sha="0" * 64)
    app = _app(config, tmp_path)
    with TestClient(app, **LOCAL) as c, TestClient(app, **REMOTE) as phone:
        _, code = _show(c)
        page = phone.get("/phone", params={"code": code})
        apk = phone.get("/phone/io.apk", params={"code": code})
    assert apk.status_code == 409 and "checksum" in apk.text.lower()
    assert f"/phone/io.apk?code={code}" not in page.text and "checksum" in page.text.lower()


def test_apk_with_no_manifest_is_refused(config, tmp_path):
    d = tmp_path / "phone-app"
    _stage(d)
    (d / "io-phone.json").unlink()
    app = _app(config, tmp_path)
    with TestClient(app, **LOCAL) as c, TestClient(app, **REMOTE) as phone:
        _, code = _show(c)
        assert phone.get("/phone/io.apk", params={"code": code}).status_code == 409


def test_everything_else_stays_gated_for_a_phone_with_only_the_code(config, tmp_path):
    app = _app(config, tmp_path)
    with TestClient(app, **LOCAL) as c, TestClient(app, **REMOTE) as phone:
        _, code = _show(c)
        for path in ("/", "/pair", "/alerts", "/phone/other"):
            assert phone.get(path, params={"code": code}).status_code in (401, 403, 404)
        assert phone.get("/", params={"code": code}).status_code == 401


def test_phone_page_is_not_served_without_a_pair_panel(config, tmp_path):
    app = _app(config, tmp_path)
    with TestClient(app, **REMOTE) as phone:
        assert phone.get("/phone", params={"code": "anything"}).status_code == 403


def test_codes_never_reach_the_logs(config, tmp_path, caplog):
    _stage(tmp_path / "phone-app")
    app = _app(config, tmp_path)
    with caplog.at_level("DEBUG"), TestClient(app, **LOCAL) as c, TestClient(app, **REMOTE) as phone:
        _, code = _show(c)
        phone.get("/phone", params={"code": code})
        phone.get("/phone/io.apk", params={"code": code})
        phone.get("/phone", params={"code": "wrongcode123"})
    ours = "\n".join(r.getMessage() for r in caplog.records
                     if not r.name.startswith(("httpx", "httpcore")))   # the test client's own chatter
    assert code not in ours and "s3cret" not in ours and "wrongcode123" not in ours


def test_check_apk_unit(tmp_path):
    assert phone_app.check_apk(tmp_path / "none").reason == "missing"
    _stage(tmp_path / "ok")
    s = phone_app.check_apk(tmp_path / "ok")
    assert s.ok and s.version == "0.1.0" and s.size == len(APK)
    (tmp_path / "ok" / "io-phone.apk").write_bytes(APK + b"tamper")      # changed after staging
    assert phone_app.check_apk(tmp_path / "ok").reason == "mismatch"
