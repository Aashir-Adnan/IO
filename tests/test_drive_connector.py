"""DriveConnector: its own scopes and keychain entry, status, and no network
unless connected."""
import socket

import pytest
from fastapi.testclient import TestClient

from io_assistant.drive.connector import (DRIVE_ACCOUNT, DRIVE_SCOPES, FILE_SCOPE, READONLY_SCOPE,
                                          DriveConnector, DriveUnavailable)
from io_assistant.service.app import create_app
from io_assistant.sync import auth as real_auth
from tests.fake_drive import FakeDrive


class FakeAuth:
    def __init__(self, token="rt-good", fail=None, scopes="all", grant=None):
        self.token, self.fail, self.grant = token, fail, grant
        self.scopes = list(DRIVE_SCOPES) if scopes == "all" else scopes
        self.calls = []

    def stored_refresh_token(self, *, account):
        self.calls.append(("token", account))
        return self.token

    def granted_scopes(self, *, account):
        return self.scopes if self.token else None

    def sign_in(self, cid, secret, **kw):
        self.calls.append(("sign_in", kw))
        if self.fail:
            raise RuntimeError(self.fail)
        self.token = "rt-good"
        self.scopes = list(self.grant if self.grant is not None else kw["scopes"])

    def clear(self, **kw):
        self.calls.append(("clear", kw))
        self.token = self.scopes = None


@pytest.fixture()
def cfg(config):
    config.sync.client_id, config.sync.client_secret = "cid", "csecret"
    return config


def test_scopes_are_readonly_plus_file_only():
    assert DRIVE_SCOPES == [READONLY_SCOPE, FILE_SCOPE]
    assert READONLY_SCOPE.endswith("/drive.readonly") and FILE_SCOPE.endswith("/drive.file")
    assert DRIVE_ACCOUNT not in ("google-drive-refresh-token", "google-gmail-refresh-token")
    assert not any("appdata" in s or s.endswith("/drive") for s in DRIVE_SCOPES)


def test_connect_uses_its_own_account_and_scopes(cfg):
    fa = FakeAuth(token=None)
    c = DriveConnector(cfg, auth=fa)
    assert c.status()["connected"] is False
    c.connect()
    c._thread.join(5)
    kw = next(k for n, k in fa.calls if n == "sign_in")
    assert kw == {"scopes": DRIVE_SCOPES, "account": DRIVE_ACCOUNT}
    assert c.status() == {"connected": True, "connecting": False, "error": None,
                          "configured": True, "needs_reconsent": False}
    c.disconnect()
    assert c.status()["connected"] is False and ("clear", {"account": DRIVE_ACCOUNT}) in fa.calls


def test_connect_failure_and_partial_grant_are_reported(cfg):
    c = DriveConnector(cfg, auth=FakeAuth(token=None, fail="window closed"))
    c.connect(); c._thread.join(5)
    assert "window closed" in c.status()["error"] and not c.status()["connected"]
    c = DriveConnector(cfg, auth=FakeAuth(token=None, grant=[FILE_SCOPE]))
    c.connect(); c._thread.join(5)
    st = c.status()
    assert st["needs_reconsent"] is True and "tick" in st["error"]


def test_client_refuses_until_set_up_connected_and_fully_granted(cfg):
    cfg.sync.client_id = ""
    with pytest.raises(DriveUnavailable) as e:
        DriveConnector(cfg, auth=FakeAuth()).client()
    assert e.value.reason == "not_set_up"
    cfg.sync.client_id = "cid"
    with pytest.raises(DriveUnavailable) as e:
        DriveConnector(cfg, auth=FakeAuth(token=None)).client()
    assert e.value.reason == "not_connected"
    with pytest.raises(DriveUnavailable) as e:
        DriveConnector(cfg, auth=FakeAuth(scopes=[FILE_SCOPE])).client()
    assert e.value.reason == "reconnect"
    assert "Reconnect Drive files" in e.value.message


def test_disconnected_connector_opens_no_socket(cfg, monkeypatch):
    opened = []
    monkeypatch.setattr(socket.socket, "connect", lambda self, addr: opened.append(addr))
    c = DriveConnector(cfg, auth=FakeAuth(token=None))
    c.status()
    with pytest.raises(DriveUnavailable):
        c.client()
    c.disconnect()
    assert opened == []


def test_a_connected_client_talks_only_to_the_configured_endpoints(cfg):
    drive = FakeDrive()
    try:
        drive.add("hi.txt", b"x")
        c = DriveConnector(cfg, auth=FakeAuth(), api=drive.base, token_uri=drive.token_uri,
                           sleep=lambda s: None)
        assert [f.name for f in c.client().list_folder("root")] == ["hi.txt"]
        assert drive.token_requests[0]["client_id"] == "cid"
    finally:
        drive.close()


def test_real_auth_reads_the_stored_refresh_token(monkeypatch):
    import keyring

    seen = {}
    monkeypatch.setattr(keyring, "get_password", lambda svc, user: seen.setdefault("u", user) and "rt")
    assert real_auth.stored_refresh_token(account="acct") == "rt" and seen["u"] == "acct"
    monkeypatch.setattr(keyring, "get_password", lambda svc, user: None)
    assert real_auth.stored_refresh_token(account="acct") is None


def test_endpoints(cfg):
    app = create_app(cfg, orchestrator=object(), engine=object(),
                     conversations=object(), voice=object())
    fa = FakeAuth()
    app.state.drive = DriveConnector(cfg, auth=fa)
    with TestClient(app) as tc:
        assert tc.get("/drive").json()["connected"] is True
        assert tc.post("/drive/disconnect").json() == {"ok": True}
        assert tc.get("/drive").json()["connected"] is False
        assert tc.post("/drive/connect").json() == {"ok": True}
