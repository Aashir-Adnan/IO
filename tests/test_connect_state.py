"""One source of truth for 'Gmail connected / needs reconnect / not set up', and a
connect card wherever a feature says it is unavailable. Fakes only."""
from __future__ import annotations

import datetime as dt

import pytest

from io_assistant.mail.turn import MailReply, MailTurn
from io_assistant.widgets.gmail import (GMAIL_ACCOUNT, GMAIL_SCOPES, READONLY_SCOPE,
                                        GmailConnector, MailUnavailable)
from tests.test_widgets_gmail import FakeAuth, FakeGmail

REVOKED = "('invalid_grant: Token has been expired or revoked.', {'error': 'invalid_grant'})"


class Boom:                      # a Gmail service whose every call fails like Google's refresh does
    def users(self):
        raise RuntimeError(REVOKED)


class AccountAuth(FakeAuth):
    """Keychain keyed by account, so a token saved under another name is invisible."""
    def __init__(self, account):
        super().__init__()
        self.account = account

    def granted_scopes(self, *, account):
        return self.scopes if account == self.account else None

    def load(self, cid, secret, **kw):
        return object() if kw.get("account") == self.account else None


def mk(config, *, cid="id", auth=None, svc=None):
    config.sync.client_id, config.sync.client_secret = cid, cid and "secret"
    a = auth or FakeAuth()
    return GmailConnector(config, auth=a, service_factory=lambda c: svc), a


def outcome(c):
    try:
        c.client()
        return "connected"
    except MailUnavailable as e:
        return e.reason


@pytest.mark.parametrize("cid,auth,state,reason", [
    ("", FakeAuth(token=None), "not_set_up", None),
    ("id", FakeAuth(token=None), "not_connected", None),
    ("id", AccountAuth("some-other-account"), "not_connected", None),   # token under another keychain account
    ("id", FakeAuth(scopes=[READONLY_SCOPE]), "reconnect", "scope"),
    ("id", FakeAuth(), "connected", None),
])
def test_settings_and_turn_path_agree(config, cid, auth, state, reason):
    c, _ = mk(config, cid=cid, auth=auth)
    s = c.status()
    assert (s["state"], s["reason"]) == (state, reason)
    assert outcome(c) == {"connected": "connected", "reconnect": "reconnect"}.get(state, state)
    assert s["connected"] == (state in ("connected", "reconnect"))


def test_a_revoked_refresh_token_is_no_longer_shown_as_connected(config):
    c, _ = mk(config, svc=Boom())
    assert c.status()["state"] == "connected"          # nothing has failed yet
    assert c.important()["error"]
    s = c.status()
    assert (s["state"], s["reason"]) == ("reconnect", "expired") and s["needs_reconsent"]
    assert outcome(c) == "reconnect"


def test_signing_in_again_clears_the_expired_flag(config):
    c, a = mk(config, svc=Boom())
    c.important()
    c.connect(); c._thread.join()
    assert c.status()["state"] == "connected"


def test_a_mail_turn_that_hits_a_revoked_token_returns_a_reconnect_card(config):
    c, _ = mk(config, svc=Boom())
    from io_assistant.mail.intent import parse
    t = MailTurn(c, None)
    r = t.handle(parse("any email from Sana?", dt.date(2026, 12, 23)), "any email from Sana?")
    assert r.kind == "error" and "Reconnect" in r.message and "invalid_grant" not in r.message
    assert r.cards[0]["type"] == "connect" and r.cards[0]["feature"] == "gmail"
    assert r.cards[0]["state"] == "reconnect"
    assert c.status()["state"] == "reconnect"          # Settings now says so too


@pytest.mark.parametrize("reason", ["not_set_up", "not_connected", "reconnect"])
def test_every_mail_unavailable_reply_carries_a_connect_card(config, reason):
    class Conn:
        def client(self):
            raise MailUnavailable(reason)
    from io_assistant.mail.intent import parse
    r = MailTurn(Conn(), None).handle(parse("any email from Sana?", dt.date(2026, 12, 23)), "any email from Sana?")
    card = r.cards[0]
    assert card["type"] == "connect" and card["feature"] == "gmail" and card["state"] == reason
    assert card["act"] == ("settings" if reason == "not_set_up" else "connect")


def test_drive_unavailable_replies_carry_a_connect_card(config):
    from io_assistant.drive.connector import DriveUnavailable
    from io_assistant.drive.turn import DriveTurn

    class Conn:
        drive_cfg = config.drive if hasattr(config, "drive") else None
        def client(self):
            raise DriveUnavailable("not_connected")
    t = DriveTurn.__new__(DriveTurn)
    t._conn = Conn()
    from io_assistant.drive.intent import parse
    r = t.handle(parse("what's in my Drive"), None)
    assert r.cards[0]["feature"] == "drive" and r.cards[0]["act"] == "connect"
