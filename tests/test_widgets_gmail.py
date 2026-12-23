import keyring
from fastapi.testclient import TestClient

from io_assistant.service.app import create_app
from io_assistant.sync import auth
from io_assistant.widgets.gmail import GMAIL_ACCOUNT, GMAIL_SCOPES, GmailConnector


class _Exec:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class FakeMessages:
    def __init__(self, ids, headers_by_id):
        self.ids, self.headers = ids, headers_by_id
        self.list_kwargs = None
        self.get_kwargs = []

    def list(self, **kw):
        self.list_kwargs = kw
        return _Exec(lambda: {"messages": [{"id": i} for i in self.ids]} if self.ids else {})

    def get(self, **kw):
        self.get_kwargs.append(kw)
        h = self.headers[kw["id"]]
        return _Exec(lambda: {"id": kw["id"], "internalDate": "1790000000000",
                              "payload": {"headers": h}})


class FakeGmail:
    def __init__(self, ids=(), headers=None):
        self.msgs = FakeMessages(list(ids), headers or {})

    def users(self):
        outer = self

        class U:
            def messages(self):
                return outer.msgs
        return U()


class FakeAuth:
    def __init__(self, token="tok", fail=None, scopes=("MODIFY",), grant=None):
        self.token, self.fail = token, fail
        # granted scopes in the keychain; None = a legacy token saved before IO tracked them
        self.scopes = list(GMAIL_SCOPES) if scopes == ("MODIFY",) else scopes
        self.grant = grant            # what a new sign-in grants (default: all asked)
        self.calls = []

    def granted_scopes(self, *, account):
        return self.scopes if self.token else None

    def load(self, cid, secret, **kw):
        self.calls.append(("load", kw))
        return object() if self.token else None

    def sign_in(self, cid, secret, **kw):
        self.calls.append(("sign_in", kw))
        if self.fail:
            raise RuntimeError(self.fail)
        self.token = "tok"
        self.scopes = list(self.grant if self.grant is not None else kw["scopes"])
        return object()

    def clear(self, **kw):
        self.calls.append(("clear", kw))
        self.token, self.scopes = None, None


def conn(config, gmail=None, **kw):
    fa = kw.pop("auth", FakeAuth())
    return GmailConnector(config, auth=fa, service_factory=lambda creds: gmail), fa


def test_important_returns_sender_and_subject_only(config):
    g = FakeGmail(["m1", "m2"], {
        "m1": [{"name": "From", "value": "Sana Ahmed <sana@example.com>"},
               {"name": "Subject", "value": "Lease renewal"}],
        "m2": [{"name": "From", "value": "billing@bank.example"}]})
    c, _ = conn(config, g)
    out = c.important(2)
    assert out["error"] is None
    assert out["items"] == [
        {"id": "m1", "from": "Sana Ahmed", "subject": "Lease renewal", "when_ms": 1790000000000},
        {"id": "m2", "from": "billing", "subject": "(no subject)", "when_ms": 1790000000000}]
    assert g.msgs.list_kwargs["q"] == "is:unread (is:starred OR (is:important category:primary))"
    assert g.msgs.list_kwargs["maxResults"] == 25          # over-fetch, then filter down
    assert all(k["format"] == "metadata" for k in g.msgs.get_kwargs)   # never message bodies


def test_no_unread_mail_is_an_empty_list(config):
    c, _ = conn(config, FakeGmail([]))
    out = c.important()
    assert out["connected"] is True and out["items"] == [] and out["error"] is None


def test_not_connected_makes_no_gmail_call(config):
    c, _ = conn(config, gmail=None, auth=FakeAuth(token=None))
    out = c.important()
    assert out["connected"] is False and out["items"] == [] and out["error"] is None


def test_api_failures_are_reported_not_raised(config):
    class Boom:
        def users(self):
            raise OSError("quota")
    c, _ = conn(config, Boom())
    out = c.important()
    assert out["items"] == [] and "quota" in out["error"]


def test_connect_uses_the_gmail_scope_and_its_own_keychain_account(config):
    c, fa = conn(config, FakeGmail(), auth=FakeAuth(token=None))
    assert c.status()["connected"] is False
    c.connect()
    c._thread.join(5)
    st = c.status()
    assert st["connected"] is True and st["error"] is None and st["needs_reconsent"] is False
    kw = next(k for name, k in fa.calls if name == "sign_in")
    assert kw["scopes"] == GMAIL_SCOPES and kw["account"] == GMAIL_ACCOUNT
    c.disconnect()
    assert c.status()["connected"] is False
    assert ("clear", {"account": GMAIL_ACCOUNT}) in fa.calls


def test_connect_failure_is_reported(config):
    c, _ = conn(config, auth=FakeAuth(token=None, fail="window closed"))
    c.connect()
    c._thread.join(5)
    assert "window closed" in c.status()["error"] and not c.status()["connected"]


def test_auth_functions_take_scopes_and_account(monkeypatch):
    seen = {}
    monkeypatch.setattr(keyring, "get_password", lambda svc, user: seen.setdefault("user", user) and "rt")
    creds = auth.load("cid", "sec", scopes=GMAIL_SCOPES, account="acct-x")
    assert seen["user"] == "acct-x"
    assert creds.scopes == GMAIL_SCOPES and creds.refresh_token == "rt"
    assert auth.SCOPES != GMAIL_SCOPES                      # sync stays Drive-only


def test_endpoints(config):
    app = create_app(config, orchestrator=object(), engine=object(),
                     conversations=object(), voice=object())
    c, _ = conn(config, FakeGmail(["m1"], {"m1": [{"name": "From", "value": "A <a@b.c>"},
                                                   {"name": "Subject", "value": "Hi"}]}))
    app.state.gmail = c
    with TestClient(app) as tc:
        assert tc.get("/gmail").json()["connected"] is True
        assert tc.get("/gmail/important").json()["items"][0]["subject"] == "Hi"
        assert tc.post("/gmail/disconnect").json() == {"ok": True}
        assert tc.get("/gmail").json()["connected"] is False


def test_a_failed_connect_shows_on_the_widget_feed_too(config):
    # the widget polls /gmail/important; a sign-in failure must not vanish
    c, _ = conn(config, auth=FakeAuth(token=None, fail="window closed"))
    c.connect()
    c._thread.join(5)
    body = c.important()
    assert body["connected"] is False and "window closed" in body["error"]


def test_status_says_whether_google_sign_in_is_set_up(config):
    config.sync.client_id, config.sync.client_secret = "", ""
    c, _ = conn(config, auth=FakeAuth(token=None))
    assert c.status()["configured"] is False
    assert c.important()["configured"] is False
    config.sync.client_id, config.sync.client_secret = "id", "secret"
    assert conn(config, auth=FakeAuth(token=None))[0].status()["configured"] is True


# --- read + write scope, re-consent -----------------------------------------
from io_assistant.widgets.gmail import MODIFY_SCOPE, READONLY_SCOPE, MailUnavailable  # noqa: E402


def test_gmail_asks_for_modify_only():
    # gmail.modify covers read, drafts, send, labels; never permanent delete or full mail
    assert GMAIL_SCOPES == [MODIFY_SCOPE] == ["https://www.googleapis.com/auth/gmail.modify"]


def test_a_legacy_read_only_token_needs_reconsent_but_the_widget_still_works(config):
    config.sync.client_id, config.sync.client_secret = "id", "secret"
    g = FakeGmail(["m1"], {"m1": [{"name": "From", "value": "A <a@b.c>"}]})
    c, fa = conn(config, g, auth=FakeAuth(scopes=None))
    st = c.status()
    assert st["connected"] is True and st["needs_reconsent"] is True
    assert c.important()["items"][0]["from"] == "A"
    # the old token is refreshed with the scope it was granted, never widened silently
    assert next(k for n, k in fa.calls if n == "load")["scopes"] == [READONLY_SCOPE]
    try:
        c.client()
        raise AssertionError("client() must refuse without the modify grant")
    except MailUnavailable as e:
        assert e.reason == "reconnect"


def test_reconnect_grants_modify(config):
    config.sync.client_id, config.sync.client_secret = "id", "secret"
    c, fa = conn(config, FakeGmail(), auth=FakeAuth(scopes=None))
    c.connect()
    c._thread.join(5)
    assert c.status()["needs_reconsent"] is False and c.status()["error"] is None
    assert c.client() is not None


def test_a_partial_grant_is_reported(config):
    c, _ = conn(config, FakeGmail(), auth=FakeAuth(token=None, grant=[READONLY_SCOPE]))
    c.connect()
    c._thread.join(5)
    st = c.status()
    assert st["needs_reconsent"] is True and "tick" in st["error"]


def test_client_refuses_when_not_connected_or_not_set_up(config):
    config.sync.client_id, config.sync.client_secret = "", ""
    c, _ = conn(config, auth=FakeAuth(token=None))
    try:
        c.client()
        raise AssertionError
    except MailUnavailable as e:
        assert e.reason == "not_set_up"
    config.sync.client_id, config.sync.client_secret = "id", "secret"
    c, _ = conn(config, auth=FakeAuth(token=None))
    try:
        c.client()
        raise AssertionError
    except MailUnavailable as e:
        assert e.reason == "not_connected"


def test_auth_stores_and_reads_granted_scopes(monkeypatch):
    store = {}
    monkeypatch.setattr(keyring, "set_password", lambda s, u, v: store.__setitem__(u, v))
    monkeypatch.setattr(keyring, "get_password", lambda s, u: store.get(u))
    monkeypatch.setattr(keyring, "delete_password", lambda s, u: store.pop(u))
    assert auth.granted_scopes(account="acct") is None
    auth.save_granted("acct", "rt", [MODIFY_SCOPE])
    assert auth.granted_scopes(account="acct") == [MODIFY_SCOPE]
    auth.clear(account="acct")
    assert store == {}


def test_the_widget_drops_bulk_automated_and_job_mail(config):
    g = FakeGmail(["a", "b", "c", "d"], {
        "a": [{"name": "From", "value": "Shop <deals@shop.example>"},
              {"name": "Subject", "value": "50% off"},
              {"name": "List-Unsubscribe", "value": "<mailto:u@shop.example>"}],
        "b": [{"name": "From", "value": "Acme <acme@greenhouse.io>"},
              {"name": "Subject", "value": "Thank you for applying"}],
        "c": [{"name": "From", "value": "Sana Ahmed <sana@gmail.com>"},
              {"name": "Subject", "value": "Lease renewal"}],
        "d": [{"name": "From", "value": "Ali <ali@x.example>"},
              {"name": "Subject", "value": "Keys"}]})
    c, _ = conn(config, g)
    out = c.important(1)
    assert [i["subject"] for i in out["items"]] == ["Lease renewal"]       # first n that pass
    assert "List-Unsubscribe" in g.msgs.get_kwargs[0]["metadataHeaders"]


def test_attachment_download_route_saves_to_default_dir(config, tmp_path, monkeypatch):
    from io_assistant.mail.client import GmailClient
    from tests.fake_gmail import FakeGmailService, attach_part, message

    monkeypatch.setenv("HOME", str(tmp_path))
    svc = FakeGmailService([message("m1", frm="A <a@b.c>", attachments=[
        attach_part("m1", 1, "a.pdf", "application/pdf", b"PDFBYTES")])])

    class Conn:
        def client(self):
            return GmailClient(svc)

    class Down:
        def client(self):
            raise MailUnavailable("not_connected")

    app = create_app(config, orchestrator=object(), engine=object(),
                     conversations=object(), voice=object())
    app.state.gmail = Conn()
    with TestClient(app) as tc:
        r = tc.post("/mail/attachment/download", json={"message_id": "m1", "attachment_id": "att-m1-1"})
        assert r.status_code == 200 and r.json()["name"] == "a.pdf"
        assert (tmp_path / "Downloads/IO/mail/a.pdf").read_bytes() == b"PDFBYTES"
        r2 = tc.post("/mail/attachment/download", json={"message_id": "m1", "attachment_id": "att-m1-1"})
        assert r2.json()["name"] == "a (1).pdf" and r2.json()["renamed"]
        assert tc.post("/mail/attachment/download",
                       json={"message_id": "m1", "attachment_id": "nope"}).status_code == 404
        app.state.gmail = Down()
        assert tc.post("/mail/attachment/download",
                       json={"message_id": "m1", "attachment_id": "x"}).status_code == 409
