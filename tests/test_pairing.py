"""Pair the phone app by QR: deterministic address discovery, payload, local
config writes, the loopback exemption, and the loopback-only /pair API."""
import os
import tomllib
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from io_assistant.service import pairing as p
from io_assistant.service.app import create_app

LOCAL = dict(base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50123))
REMOTE = dict(base_url="http://100.101.102.103:8765", client=("100.64.0.9", 50123))


# ---- addresses -------------------------------------------------------------

def test_tailscale_first_then_lan_and_noise_dropped():
    addrs = p.reachable_addresses({
        "lo": ["127.0.0.1", "::1"],
        "wlo1": ["192.168.1.20", "fe80::1"],
        "docker0": ["172.17.0.1"],
        "br-4ede05c8fb2a": ["172.18.0.1"],
        "veth1": ["10.9.9.9"],
        "tailscale0": ["100.101.102.103", "fd7a:115c:a1e0::1"],
        "eth0": ["8.8.8.8"],            # public: never offered
        "eno2": ["10.0.0.233"],
    })
    assert [(a["ip"], a["kind"]) for a in addrs] == [
        ("100.101.102.103", "tailscale"),
        ("10.0.0.233", "lan"),
        ("192.168.1.20", "lan"),
    ]


def test_cgnat_range_counts_as_tailscale_whatever_the_interface_name():
    addrs = p.reachable_addresses({"Tailscale": ["100.70.1.2"], "utun3": ["100.127.255.1"]})
    assert {a["kind"] for a in addrs} == {"tailscale"}


def test_windows_virtual_adapters_are_not_offered():
    addrs = p.reachable_addresses({
        "vEthernet (WSL)": ["172.20.0.1"], "VirtualBox Host-Only Network": ["192.168.56.1"],
        "Wi-Fi": ["192.168.0.5"],
    })
    assert [a["ip"] for a in addrs] == ["192.168.0.5"]


# ---- payload / qr ----------------------------------------------------------

def test_payload_round_trips_url_and_token():
    s = p.pair_payload("http://100.101.102.103:8765", "a+b/c=d")
    assert s.startswith("io-pair:v1?")
    q = parse_qs(urlsplit(s.replace("io-pair:", "io-pair://x/", 1)).query)
    assert q == {"url": ["http://100.101.102.103:8765"], "token": ["a+b/c=d"]}


def test_qr_svg_is_inline_svg():
    svg = p.qr_svg("io-pair:v1?url=http%3A%2F%2F1.2.3.4%3A8765&token=x")
    assert svg.lstrip().startswith("<svg") and "<?xml" not in svg
    assert "viewBox" in svg and 'width="' not in svg.split(">")[0]   # scales to its box


def test_new_token_is_long_and_url_safe():
    a, b = p.new_token(), p.new_token()
    assert a != b and len(a) >= 40 and all(c.isalnum() or c in "-_" for c in a)


# ---- config.local.toml writes ---------------------------------------------

def test_set_local_keys_creates_the_file(tmp_path):
    f = tmp_path / "config.local.toml"
    p.set_local_keys(f, "service", {"remote_token": "t0k"})
    assert tomllib.loads(f.read_text())["service"]["remote_token"] == "t0k"
    if os.name == "posix":
        assert (f.stat().st_mode & 0o777) == 0o600


def test_set_local_keys_keeps_comments_and_other_keys(tmp_path):
    f = tmp_path / "config.local.toml"
    f.write_text('# mine\n[backend]\nprovider = "local"\n\n[service]\nport = 9000 # keep\n'
                 'remote_token = "old"\n\n[web]\nenabled = true\n')
    p.set_local_keys(f, "service", {"remote_token": "new", "remote_host": "100.1.2.3"})
    text = f.read_text()
    assert "# mine" in text and "# keep" in text
    d = tomllib.loads(text)
    assert d["service"] == {"port": 9000, "remote_token": "new", "remote_host": "100.1.2.3"}
    assert d["backend"]["provider"] == "local" and d["web"]["enabled"] is True


def test_set_local_keys_appends_a_missing_table(tmp_path):
    f = tmp_path / "config.local.toml"
    f.write_text('[web]\nenabled = true\n')
    p.set_local_keys(f, "service", {"remote_host": ""})
    assert tomllib.loads(f.read_text()) == {"web": {"enabled": True}, "service": {"remote_host": ""}}


# ---- what the runner binds -------------------------------------------------

def test_listen_addresses_default_is_loopback_only(config):
    assert p.listen_addresses(config) == ["127.0.0.1"]


def test_remote_host_is_bound_only_with_a_token(config):
    config.service.remote_host = "100.101.102.103"
    assert p.listen_addresses(config) == ["127.0.0.1"]          # never exposed unauthenticated
    config.service.remote_token = "t"
    assert p.listen_addresses(config) == ["127.0.0.1", "100.101.102.103"]


# ---- the service -----------------------------------------------------------

def _app(config, tmp_path):
    app = create_app(config, orchestrator=object(), engine=object(),
                     conversations=object(), voice=object())
    app.state.local_config_path = tmp_path / "config.local.toml"
    app.state.ifaddrs = lambda: {"tailscale0": ["100.101.102.103"], "wlo1": ["192.168.1.20"]}
    return app


def test_desktop_window_on_loopback_needs_no_token(config, tmp_path):
    config.service.remote_token = "s3cret"
    with TestClient(_app(config, tmp_path), **LOCAL) as c:
        assert c.get("/").status_code == 200


def test_forwarded_or_foreign_host_is_not_treated_as_local(config, tmp_path):
    config.service.remote_token = "s3cret"
    with TestClient(_app(config, tmp_path), **LOCAL) as c:
        assert c.get("/", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 401
        assert c.get("/", headers={"Host": "evil.example:8765"}).status_code == 401


def test_pair_api_refuses_remote_callers_even_with_the_token(config, tmp_path):
    config.service.remote_token = "s3cret"
    with TestClient(_app(config, tmp_path), **REMOTE) as c:
        r = c.get("/pair", headers={"Authorization": "Bearer s3cret"})
        assert r.status_code == 403


def test_pair_status_lists_addresses_and_says_loopback_only(config, tmp_path):
    with TestClient(_app(config, tmp_path), **LOCAL) as c:
        s = c.get("/pair").json()
    assert s["token_set"] is False
    assert [a["ip"] for a in s["addresses"]] == ["100.101.102.103", "192.168.1.20"]
    assert all(a["listening"] is False for a in s["addresses"])
    assert s["loopback_only"] is True


def test_bind_creates_a_token_first_and_writes_only_the_local_file(config, tmp_path):
    with TestClient(_app(config, tmp_path), **LOCAL) as c:
        r = c.post("/pair/bind", json={"address": "100.101.102.103"})
        assert r.status_code == 200 and r.json()["needs_restart"] is True
        s = c.get("/pair").json()
    d = tomllib.loads((tmp_path / "config.local.toml").read_text())["service"]
    assert d["remote_host"] == "100.101.102.103" and len(d["remote_token"]) >= 40
    assert s["token_set"] is True and s["pending_host"] == "100.101.102.103"
    assert "remote_token" not in str(s)          # the status never echoes the token


def test_bind_refuses_an_address_that_is_not_ours(config, tmp_path):
    with TestClient(_app(config, tmp_path), **LOCAL) as c:
        assert c.post("/pair/bind", json={"address": "8.8.8.8"}).status_code == 400


def test_show_refuses_until_the_address_is_listening(config, tmp_path):
    with TestClient(_app(config, tmp_path), **LOCAL) as c:
        r = c.post("/pair/show", json={"address": "100.101.102.103"})
    assert r.status_code == 409


def _listening_app(config, tmp_path):
    config.service.remote_token = "s3cret"
    config.service.remote_host = "100.101.102.103"
    return _app(config, tmp_path)


def test_show_returns_payload_and_qr_for_a_listening_address(config, tmp_path):
    with TestClient(_listening_app(config, tmp_path), **LOCAL) as c:
        r = c.post("/pair/show", json={"address": "100.101.102.103"}).json()
    u = urlsplit(r["payload"])
    assert (u.scheme, u.netloc, u.path) == ("http", "100.101.102.103:8765", "/phone")
    assert "s3cret" not in r["payload"]
    assert r["svg"].startswith("<svg") and r["expires_in"] > 0


def test_first_authed_remote_call_after_show_marks_paired(config, tmp_path):
    app = _listening_app(config, tmp_path)
    with TestClient(app, **LOCAL) as c, TestClient(app, **REMOTE) as phone:
        c.post("/pair/show", json={"address": "100.101.102.103"})
        assert c.get("/pair/status").json()["paired"] is False
        phone.get("/health")                                     # unauthenticated: not a pairing
        assert c.get("/pair/status").json()["paired"] is False
        assert phone.get("/alerts", headers={"Authorization": "Bearer nope"}).status_code == 401
        assert c.get("/pair/status").json()["paired"] is False
        phone.get("/", headers={"Authorization": "Bearer s3cret"})
        assert c.get("/pair/status").json()["paired"] is True


def test_rotate_invalidates_the_old_token_at_once(config, tmp_path):
    app = _listening_app(config, tmp_path)
    with TestClient(app, **LOCAL) as c, TestClient(app, **REMOTE) as phone:
        assert phone.get("/", headers={"Authorization": "Bearer s3cret"}).status_code == 200
        r = c.post("/pair/rotate").json()
        assert phone.get("/", headers={"Authorization": "Bearer s3cret"}).status_code == 401
    new = tomllib.loads((tmp_path / "config.local.toml").read_text())["service"]["remote_token"]
    assert new != "s3cret" and r["ok"] is True


def test_unbind_clears_the_remote_host(config, tmp_path):
    with TestClient(_listening_app(config, tmp_path), **LOCAL) as c:
        assert c.post("/pair/unbind").json()["needs_restart"] is True
    assert tomllib.loads((tmp_path / "config.local.toml").read_text())["service"]["remote_host"] == ""


def test_websockets_are_token_gated_too(config, tmp_path):
    from starlette.websockets import WebSocketDisconnect

    config.service.remote_token = "s3cret"
    with TestClient(_app(config, tmp_path), **REMOTE) as phone:
        with pytest.raises(WebSocketDisconnect):
            with phone.websocket_connect("/ws") as ws:
                ws.receive_text()


def test_runner_binds_loopback_and_the_remote_address(config):
    from io_assistant.service.runner import bind_sockets

    assert bind_sockets(config) is None                  # default: unchanged
    config.service.port = 0
    config.service.remote_token = "t"
    config.service.remote_host = "127.0.0.2"             # a second loopback stands in for 100.x
    socks = bind_sockets(config)
    try:
        assert [s.getsockname()[0] for s in socks] == ["127.0.0.1", "127.0.0.2"]
    finally:
        for s in socks:
            s.close()


def test_runner_skips_a_remote_address_it_cannot_bind(config):
    from io_assistant.service.runner import bind_sockets

    config.service.port = 0
    config.service.remote_token = "t"
    config.service.remote_host = "203.0.113.7"           # TEST-NET: not on this machine
    socks = bind_sockets(config)
    try:
        assert [s.getsockname()[0] for s in socks] == ["127.0.0.1"]
    finally:
        for s in socks:
            s.close()
