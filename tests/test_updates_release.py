"""Release-based updates for installed builds (no git checkout).

The manifest is served by a real local HTTP server — the code under test does
a plain GET exactly as it would against GitHub."""
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from io_assistant.updates import release as rel


# ── versions ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("newer, older", [
    ("0.1.1", "0.1.0"),
    ("v0.2.0", "0.1.9"),
    ("0.1.0", "0.1.0-rc2"),
    ("0.1.0-rc2", "0.1.0-rc1"),
    ("0.1.0-rc10", "0.1.0-rc9"),
    ("1.0.0", "0.99.99"),
])
def test_is_newer(newer, older):
    assert rel.is_newer(newer, older)
    assert not rel.is_newer(older, newer)


def test_same_version_is_not_newer():
    assert not rel.is_newer("v0.1.0", "0.1.0")


def test_bad_version_raises():
    with pytest.raises(rel.ReleaseError):
        rel.parse_version("latest")


# ── install marker ──────────────────────────────────────────────────────────

def test_read_install_none_for_a_checkout(tmp_path):
    assert rel.read_install(tmp_path) is None


def test_read_install(tmp_path):
    (tmp_path / "install.json").write_text(json.dumps({
        "kind": "release", "version": "0.1.0", "platform": "linux-x86_64",
        "manifest_url": "https://example.invalid/latest.json"}))
    info = rel.read_install(tmp_path)
    assert info.version == "0.1.0" and info.platform == "linux-x86_64"
    assert info.manifest_url.endswith("latest.json")


def test_read_install_ignores_garbage(tmp_path):
    (tmp_path / "install.json").write_text("{not json")
    assert rel.read_install(tmp_path) is None


# ── manifest + check against a real local server ────────────────────────────

class _Server:
    def __init__(self, files: dict[str, bytes]):
        files_ = files

        class H(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                if self.path in files_:
                    body = files_[self.path]
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/redirect.json":
                    self.send_response(302)
                    self.send_header("Location", "/latest.json")
                    self.end_headers()
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        self.t = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.t.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()


def _manifest(base: str, payload: bytes, version="0.2.0") -> dict:
    return {
        "version": version, "tag": f"v{version}",
        "notes_url": "https://example.invalid/notes",
        "assets": {"linux-x86_64": {
            "name": "IO.run", "url": f"{base}/IO.run",
            "sha256": hashlib.sha256(payload).hexdigest(), "size": len(payload)}},
    }


def _info(url, version="0.1.0"):
    return rel.InstallInfo(kind="release", version=version, platform="linux-x86_64",
                           manifest_url=url)


def test_check_finds_newer_release_through_a_redirect():
    payload = b"#!/bin/sh\necho new\n"
    srv = _Server({})
    with srv:
        srv_files = {"/latest.json": json.dumps(_manifest(srv.url, payload)).encode()}
        _swap(srv, srv_files)
        s = rel.check_release(_info(f"{srv.url}/redirect.json"))
    assert s.error is None and s.available and s.kind == "release"
    assert s.version == "0.1.0" and s.latest == "0.2.0"
    assert s.asset["name"] == "IO.run"


def test_check_up_to_date():
    srv = _Server({})
    with srv:
        _swap(srv, {"/latest.json": json.dumps(_manifest(srv.url, b"x", "0.1.0")).encode()})
        s = rel.check_release(_info(f"{srv.url}/latest.json"))
    assert s.error is None and not s.available and s.latest == "0.1.0"


def test_check_without_an_asset_for_this_platform_is_not_available():
    srv = _Server({})
    with srv:
        m = _manifest(srv.url, b"x")
        m["assets"] = {"windows-x64": m["assets"]["linux-x86_64"]}
        _swap(srv, {"/latest.json": json.dumps(m).encode()})
        s = rel.check_release(_info(f"{srv.url}/latest.json"))
    assert not s.available and "no download" in s.error


def test_check_failure_lands_in_error_never_raises():
    s = rel.check_release(_info("http://127.0.0.1:9/latest.json"), timeout=1)
    assert not s.available and s.error


def test_download_verifies_sha256(tmp_path):
    payload = b"#!/bin/sh\necho new\n"
    srv = _Server({})
    with srv:
        _swap(srv, {"/IO.run": payload})
        asset = _manifest(srv.url, payload)["assets"]["linux-x86_64"]
        p = rel.download_asset(asset, tmp_path)
        assert p.read_bytes() == payload and p.name == "IO.run"
        bad = dict(asset, sha256="0" * 64)
        with pytest.raises(rel.ReleaseError, match="checksum"):
            rel.download_asset(bad, tmp_path / "b")
    assert not (tmp_path / "b" / "IO.run").exists()


def test_platform_key_is_known_here():
    assert rel.platform_key() in {"linux-x86_64", "windows-x64", None}


def test_update_command_linux(tmp_path):
    cmd = rel.update_command(Path("/dl/IO.run"), Path("/home/u/.local/share/io-app"),
                             "linux-x86_64", pid=42)
    assert cmd[:2] == ["sh", "/dl/IO.run"]
    assert "--update" in cmd and "--yes" in cmd
    assert cmd[cmd.index("--prefix") + 1] == "/home/u/.local/share/io-app"
    assert cmd[cmd.index("--wait-pid") + 1] == "42"


def test_update_command_windows():
    cmd = rel.update_command(Path("C:/dl/IO-setup.exe"), Path("C:/IO"), "windows-x64", pid=7)
    assert cmd[0] == "powershell"
    joined = " ".join(cmd)
    assert "Wait-Process -Id 7" in joined and "/SILENT" in joined and "/RELAUNCH" in joined


def _swap(srv: _Server, files: dict[str, bytes]) -> None:
    """Point the running handler at `files` (the URL is only known once bound)."""
    h = srv.httpd.RequestHandlerClass
    orig = h.do_GET

    def do_GET(self):  # noqa: N802
        if self.path in files:
            body = files[self.path]
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            orig(self)

    h.do_GET = do_GET


# ── pre-release channel ─────────────────────────────────────────────────────

STABLE = "https://github.com/o/r/releases/latest/download/latest.json"
CHANNEL = "https://github.com/o/r/releases/download/prerelease-channel/latest.json"


def test_manifest_url_stable_install_keeps_baked_url():
    assert rel.manifest_url_for(_info(STABLE, "0.1.0")) == STABLE


def test_manifest_url_prerelease_install_reads_the_channel():
    assert rel.manifest_url_for(_info(STABLE, "0.1.0-rc4")) == CHANNEL


def test_manifest_url_prerelease_with_other_host_is_untouched():
    u = "http://127.0.0.1:1/latest.json"
    assert rel.manifest_url_for(_info(u, "0.1.0-rc4")) == u


def test_explicit_override_wins_over_the_channel():
    assert rel.manifest_url_for(_info(STABLE, "0.1.0-rc4"), "http://x/y.json") == "http://x/y.json"


def test_check_404_is_quiet_no_manifest_yet():
    srv = _Server({})
    with srv:
        s = rel.check_release(_info(f"{srv.url}/nothing.json"))
    assert s.error is None and not s.available and not s.latest
