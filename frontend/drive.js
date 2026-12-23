// Drive-files connection status → what Account & sync says, plus the setup steps
// shown as a visual checklist. Pure, so it is unit-tested (tests/test_frontend_drive.py).
// Mirrors docs/drive-files-setup.md.
export const DRIVE_STEPS = [
  { title: "Make a Google Cloud project", body: "console.cloud.google.com → New project (free)." },
  { title: "Turn on the Drive API", body: "APIs & Services → Library → Google Drive API → Enable." },
  { title: "Consent screen: In production", body: "Audience → External → Publish app. Left in \"Testing\", Google ends access after 7 days." },
  { title: "Create a Desktop client", body: "Credentials → Create credentials → OAuth client ID → Desktop app." },
  { title: "Paste the ID and secret", body: "Into config.local.toml under [sync] as client_id and client_secret, restart IO, then Connect Drive files." },
];

export function driveMessage(s) {
  const none = { canConnect: false, canDisconnect: false, busy: false, state: "off", showGuide: false };
  if (!s) return { ...none, text: "Couldn't reach IO for the Drive status." };
  const err = s.error ? ` ${s.error}` : "";
  if (s.configured === false) {
    return {
      ...none, state: "setup", showGuide: true,
      text: "Drive files aren't set up: add your Google OAuth desktop client ([sync] client_id and client_secret) to config.local.toml.",
    };
  }
  if (s.connecting) {
    return { ...none, state: "busy", busy: true, text: "Finish signing in in your browser…" };
  }
  if (!s.connected) {
    return {
      ...none, state: "off", canConnect: true, connectLabel: "Connect Drive files", showGuide: true,
      text: `Drive files not connected. IO can't see your Drive until you connect.${err}`,
    };
  }
  if (s.needs_reconsent) {
    return {
      ...none, state: "warn", canConnect: true, connectLabel: "Reconnect Drive files", canDisconnect: true,
      text: `Drive needs reconnecting. Tick every box on Google's screen.${err}`,
    };
  }
  return {
    ...none, state: "on", canDisconnect: true,
    text: `Drive files connected. IO can find and download your files; uploads go to an "IO uploads" folder and wait for your Allow.${err}`,
  };
}
