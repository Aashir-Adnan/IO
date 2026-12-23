"""The Drive *files* connection: sign-in state and the `DriveClient` chat and the
agent use.

Scopes: `drive.readonly` (find and fetch existing files) + `drive.file` (create
and change only the files IO itself made). A separate "Connect Drive files"
sign-in with its own keychain entry: the memory-sync grant (`drive.appdata`) and
the Gmail grant are never reused or widened. The service calls Google; the
browser never does. See rules/local-first.md, case 14."""
from __future__ import annotations

import threading

from io_assistant.config import Config

READONLY_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"
DRIVE_SCOPES = [READONLY_SCOPE, FILE_SCOPE]
DRIVE_ACCOUNT = "google-drive-files-refresh-token"

UNAVAILABLE = {
    "not_set_up": ("Drive files aren't set up yet: IO needs your Google OAuth client in "
                   "config.local.toml (see docs/drive-files-setup.md)."),
    "not_connected": "Drive isn't connected. Connect it in Settings → Account & sync → Connect Drive files.",
    "reconnect": ("Drive needs reconnecting: Settings → Account & sync → Reconnect Drive files, "
                  "and tick every box on Google's screen."),
}


class DriveUnavailable(Exception):
    """reason: not_set_up | not_connected | reconnect"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason

    @property
    def message(self) -> str:
        return UNAVAILABLE.get(self.reason, UNAVAILABLE["not_connected"])


class DriveConnector:
    def __init__(self, config: Config, *, auth=None, api: str | None = None,
                 token_uri: str | None = None, sleep=None):
        self._cfg = config.sync              # the same user-supplied Google OAuth client
        self.drive_cfg = config.drive
        self._auth = auth
        self._api, self._token_uri, self._sleep = api, token_uri, sleep
        self._thread: threading.Thread | None = None
        self.connecting = False
        self.error: str | None = None

    @property
    def _a(self):
        if self._auth is None:
            from io_assistant.sync import auth

            self._auth = auth
        return self._auth

    @property
    def configured(self) -> bool:
        return bool(self._cfg.client_id and self._cfg.client_secret)

    def _token(self) -> str | None:
        return self._a.stored_refresh_token(account=DRIVE_ACCOUNT)

    def _connected(self) -> bool:
        return self._token() is not None

    def _scopes_ok(self) -> bool:
        g = self._a.granted_scopes(account=DRIVE_ACCOUNT)
        return g is not None and all(s in g for s in DRIVE_SCOPES)

    def status(self) -> dict:
        connected = self._connected()
        return {"connected": connected, "connecting": self.connecting, "error": self.error,
                "configured": self.configured,
                "needs_reconsent": connected and not self._scopes_ok()}

    def connect(self) -> dict:
        """Browser consent in the background; poll status()."""
        if self.connecting:
            return {"ok": True}
        self.connecting, self.error = True, None

        def run():
            try:
                self._a.sign_in(self._cfg.client_id, self._cfg.client_secret,
                                scopes=DRIVE_SCOPES, account=DRIVE_ACCOUNT)
                if not self._scopes_ok():
                    self.error = ("Google didn't grant every permission. Connect again and tick "
                                  "every Drive box on Google's screen.")
            except Exception as e:  # noqa: BLE001
                self.error = str(e) or type(e).__name__
            finally:
                self.connecting = False

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        return {"ok": True}

    def disconnect(self) -> None:
        self._a.clear(account=DRIVE_ACCOUNT)
        self.error = None

    def client(self):
        """A DriveClient, or DriveUnavailable(reason). Opens no socket by itself."""
        if not self.configured:
            raise DriveUnavailable("not_set_up")
        token = self._token()
        if token is None:
            raise DriveUnavailable("not_connected")
        if not self._scopes_ok():
            raise DriveUnavailable("reconnect")
        from io_assistant.drive.client import API, TOKEN_URI, DriveClient, TokenSource

        kw = {} if self._sleep is None else {"sleep": self._sleep}
        return DriveClient(
            TokenSource(token, self._cfg.client_id, self._cfg.client_secret,
                        token_uri=self._token_uri or TOKEN_URI),
            api=self._api or API, **kw)
