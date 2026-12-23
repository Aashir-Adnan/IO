// Gmail connection status → what Account & sync and the Important widget say.
// Pure, so it is unit-tested (tests/test_frontend_gmail.py).
export function gmailMessage(s) {
  if (!s) return { text: "Couldn't reach IO for the Gmail status.", canConnect: false, canDisconnect: false, busy: false };
  const err = s.error ? ` ${s.error}` : "";
  if (s.configured === false) {
    return {
      text: "Gmail isn't set up: add your Google OAuth desktop client ([sync] client_id and client_secret) to config.local.toml.",
      canConnect: false, canDisconnect: false, busy: false, showGuide: true,
    };
  }
  if (s.connecting) {
    return { text: "Finish signing in in your browser…", canConnect: false, canDisconnect: false, busy: true };
  }
  if (!s.connected) {
    return { text: `Gmail not connected.${err}`, canConnect: true, connectLabel: "Connect Gmail", canDisconnect: false, busy: false };
  }
  if (s.reason === "expired") {
    return {
      text: `Google ended IO's Gmail access (expired or revoked). Reconnect to read and send mail.${err}`,
      canConnect: true, connectLabel: "Reconnect Gmail", canDisconnect: true, busy: false,
    };
  }
  if (s.needs_reconsent) {
    return {
      text: `Gmail is connected read-only. Reconnect to let IO read, draft and send mail (you approve every send).${err}`,
      canConnect: true, connectLabel: "Reconnect Gmail", canDisconnect: true, busy: false,
    };
  }
  return {
    text: `Gmail connected. IO can read, search and draft your mail; sending, archiving and marking read wait for your Allow.${err}`,
    canConnect: false, canDisconnect: true, busy: false,
  };
}
