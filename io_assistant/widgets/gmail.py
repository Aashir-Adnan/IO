"""The Gmail connection: sign-in state, the Important widget feed, and the
`GmailClient` chat uses.

Scope `gmail.modify` (read, drafts, send, labels; never permanent delete). The
widget reads metadata only (sender + subject). A separate "Connect Gmail"
sign-in with its own keychain entry, so the Drive sync grant is never widened.
A token granted fewer scopes (the old read-only grant, or an unticked box) keeps
the widget working but reports `needs_reconsent` and refuses chat mail. The
service calls Google; the browser never does. See rules/local-first.md, case 10."""
from __future__ import annotations

import threading
from email.utils import parseaddr

from io_assistant.config import Config

READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
MODIFY_SCOPE = "https://www.googleapis.com/auth/gmail.modify"
GMAIL_SCOPES = [MODIFY_SCOPE]
GMAIL_ACCOUNT = "google-gmail-refresh-token"
QUERY = "is:unread (is:starred OR (is:important category:primary))"
FETCH = 25            # over-fetch, then drop bulk / automated / job mail (mail_filter.py)
_WIDGET_HEADERS = ["From", "Subject", "Date", "List-Unsubscribe", "List-Id",
                   "Precedence", "Auto-Submitted"]


class MailUnavailable(Exception):
    """reason: not_set_up | not_connected | reconnect"""

    def __init__(self, reason: str, why: str | None = None):
        super().__init__(reason)
        self.reason = reason
        self.why = why          # for reason "reconnect": scope | expired


def is_auth_failure(e: Exception) -> bool:
    """Google refused the stored refresh token (revoked, or a Testing-mode
    consent screen's 7-day expiry): only signing in again fixes it."""
    s = f"{type(e).__name__} {e}".lower()
    return "invalid_grant" in s or "refresherror" in s or "invalid credentials" in s


def _sender(raw: str) -> str:
    name, addr = parseaddr(raw or "")
    return name or (addr.split("@")[0] if addr else "Unknown")


class GmailConnector:
    def __init__(self, config: Config, *, auth=None, service_factory=None):
        self._cfg = config.sync              # the same Google OAuth client as sync
        self._auth = auth
        self._service_factory = service_factory
        self._creds = None
        self._thread: threading.Thread | None = None
        self.connecting = False
        self.error: str | None = None
        self.expired = False                 # Google refused the token (see note_failure)

    @property
    def _a(self):
        if self._auth is None:
            from io_assistant.sync import auth

            self._auth = auth
        return self._auth

    def _granted(self) -> list[str]:
        g = self._a.granted_scopes(account=GMAIL_ACCOUNT)
        return list(g) if g is not None else [READONLY_SCOPE]   # pre-tracking token

    def _connected(self) -> bool:
        # re-read the keychain each time: a token removed elsewhere must not look connected
        self._creds = self._a.load(self._cfg.client_id, self._cfg.client_secret,
                                   scopes=self._granted(), account=GMAIL_ACCOUNT)
        return self._creds is not None

    def note_failure(self, e: Exception) -> bool:
        """Record a failed Gmail call; True if it means the token must be replaced."""
        if is_auth_failure(e):
            self.expired = True
        return self.expired

    def state(self) -> tuple[str, str | None]:
        """The one answer Settings, the widget and chat all use:
        (not_set_up | not_connected | reconnect | connected, why)."""
        if not self.configured:
            return "not_set_up", None
        return self._token_state()

    def _token_state(self) -> tuple[str, str | None]:
        if not self._connected():
            return "not_connected", None
        if MODIFY_SCOPE not in self._granted():
            return "reconnect", "scope"
        if self.expired:
            return "reconnect", "expired"
        return "connected", None

    def needs_reconsent(self) -> bool:
        return self._token_state()[0] == "reconnect"

    @property
    def configured(self) -> bool:
        """Google sign-in needs your own OAuth client ([sync] client_id/secret)."""
        return bool(self._cfg.client_id and self._cfg.client_secret)

    def status(self) -> dict:
        state, why = self.state()
        tstate = self._token_state()[0]          # a token can exist without a configured client
        return {"connected": tstate != "not_connected", "connecting": self.connecting,
                "error": self.error, "configured": self.configured,
                "state": state, "reason": why, "needs_reconsent": tstate == "reconnect"}

    def connect(self) -> dict:
        """Browser consent in the background; poll status()."""
        if self.connecting:
            return {"ok": True}
        self.connecting, self.error = True, None

        def run():
            try:
                self.expired = False
                self._creds = self._a.sign_in(self._cfg.client_id, self._cfg.client_secret,
                                              scopes=GMAIL_SCOPES, account=GMAIL_ACCOUNT)
                if MODIFY_SCOPE not in self._granted():
                    self.error = ("Google didn't grant mail access. Connect again and tick "
                                  "\"Read, compose and send emails\".")
            except Exception as e:  # noqa: BLE001
                self.error = str(e) or type(e).__name__
            finally:
                self.connecting = False

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        return {"ok": True}

    def disconnect(self) -> None:
        self._a.clear(account=GMAIL_ACCOUNT)
        self._creds, self.error, self.expired = None, None, False

    def client(self):
        """A GmailClient for chat, or MailUnavailable(reason)."""
        state, why = self.state()
        if state != "connected":
            raise MailUnavailable(state, why)
        from io_assistant.mail.client import GmailClient

        return GmailClient(self._service())

    def _service(self):
        if self._service_factory is not None:
            return self._service_factory(self._creds)
        from googleapiclient.discovery import build

        return build("gmail", "v1", credentials=self._creds, cache_discovery=False)

    def important(self, n: int = 6) -> dict:
        if not self._connected():
            # a failed sign-in stays visible on the widget until the next try
            return {"connected": False, "items": [], "error": self.error,
                    "configured": self.configured, "needs_reconsent": False}
        try:
            msgs = self._service().users().messages()
            from io_assistant.widgets.mail_filter import noise_reason

            ids = msgs.list(userId="me", q=QUERY, maxResults=FETCH).execute().get("messages", [])
            items = []
            for ref in ids:
                if len(items) >= n:
                    break
                m = msgs.get(userId="me", id=ref["id"], format="metadata",
                             metadataHeaders=_WIDGET_HEADERS).execute()
                h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}
                if noise_reason(h, starred="STARRED" in (m.get("labelIds") or [])):
                    continue
                items.append({"id": m["id"], "from": _sender(h.get("from", "")),
                              "subject": h.get("subject") or "(no subject)",
                              "when_ms": int(m.get("internalDate", 0))})
            return {"connected": True, "items": items, "error": None,
                    "needs_reconsent": self.needs_reconsent()}
        except Exception as e:  # noqa: BLE001 — quota, revoked token, network
            self.note_failure(e)
            return {"connected": True, "items": [], "error": str(e) or type(e).__name__,
                    "needs_reconsent": self.needs_reconsent()}
