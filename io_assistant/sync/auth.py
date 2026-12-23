"""Google OAuth for memory sync (loopback flow, `drive.appdata` scope only).

The refresh token — never the password — is kept in the OS keychain. The user
signs in in their own browser; IO never sees their credentials. Setup steps for
the Google Cloud OAuth client are in .claude/knowledge/memory-sync.md."""
from __future__ import annotations

SCOPES = ["https://www.googleapis.com/auth/drive.appdata"]
_TOKEN_URI = "https://oauth2.googleapis.com/token"
_SERVICE, _USER = "io-assistant", "google-drive-refresh-token"


def _client_config(client_id: str, client_secret: str) -> dict:
    return {"installed": {
        "client_id": client_id, "client_secret": client_secret,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": _TOKEN_URI, "redirect_uris": ["http://localhost"]}}


def sign_in(client_id: str, client_secret: str, *, scopes=None, account: str = _USER):
    """Open the browser for consent (blocks until done); returns Credentials.
    `scopes`/`account` default to the Drive sync grant; the Gmail widget uses its
    own scope and keychain entry so the two consents never widen each other."""
    if not client_id or not client_secret:
        raise RuntimeError("Set [sync] client_id and client_secret in config.local.toml first "
                           "(see .claude/knowledge/memory-sync.md).")
    import keyring
    from google_auth_oauthlib.flow import InstalledAppFlow

    import os

    # Google may grant fewer scopes than asked (unticked box): keep the token
    # and let the caller compare, instead of oauthlib raising.
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
    flow = InstalledAppFlow.from_client_config(
        _client_config(client_id, client_secret), scopes or SCOPES)
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent",
                                  open_browser=True)
    if not creds.refresh_token:
        raise RuntimeError("Google returned no refresh token; revoke IO's access at "
                           "myaccount.google.com/permissions and sign in again.")
    granted = list(getattr(creds, "granted_scopes", None) or creds.scopes or scopes or SCOPES)
    save_granted(account, creds.refresh_token, granted)
    return creds


def save_granted(account: str, refresh_token: str, scopes) -> None:
    """The refresh token plus the scopes Google actually granted (a user can
    untick a box on the consent screen), so a scope change is noticed."""
    import keyring

    keyring.set_password(_SERVICE, account, refresh_token)
    keyring.set_password(_SERVICE, account + ".scopes", " ".join(scopes))


def granted_scopes(*, account: str = _USER) -> list[str] | None:
    """Scopes granted with the stored token; None if unknown (a token saved
    before IO tracked them) or not signed in."""
    import keyring

    raw = keyring.get_password(_SERVICE, account + ".scopes")
    return raw.split() if raw else None


def load(client_id: str, client_secret: str, *, scopes=None, account: str = _USER):
    """Credentials from the stored refresh token, or None if not signed in."""
    import keyring
    from google.oauth2.credentials import Credentials

    token = keyring.get_password(_SERVICE, account)
    if not token:
        return None
    return Credentials(None, refresh_token=token, token_uri=_TOKEN_URI,
                       client_id=client_id, client_secret=client_secret, scopes=scopes or SCOPES)


def stored_refresh_token(*, account: str = _USER) -> str | None:
    """The raw refresh token for `account` (OS keychain), or None."""
    import keyring

    return keyring.get_password(_SERVICE, account) or None


def clear(*, account: str = _USER) -> None:
    import keyring

    for user in (account, account + ".scopes"):
        try:
            keyring.delete_password(_SERVICE, user)
        except (keyring.errors.PasswordDeleteError, KeyError):
            pass


def build_service(creds):
    from googleapiclient.discovery import build

    return build("drive", "v3", credentials=creds, cache_discovery=False)
