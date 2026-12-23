// Settings is a short list of collapsed categories. Pure helpers (tested under
// node, tests/test_frontend_settingsmap.py): which categories exist, the
// one-open-at-a-time accordion, and the one-glyph status dot on a closed row.
export const CATEGORIES = [
  { id: "account", icon: "user", label: "Account" },
  { id: "voice", icon: "mic", label: "Voice" },
  { id: "import", icon: "download", label: "Import" },
  { id: "phone", icon: "phone", label: "Phone" },
  { id: "updates", icon: "refresh", label: "Updates" },
  { id: "advanced", icon: "gear", label: "Advanced" },
];

// Accordion: opening one closes the other; a second tap closes it.
export const toggle = (open, id) => (open === id ? null : id);

// A status message (syncMessage / gmailMessage / driveMessage / updateMessage)
// "needs attention" when the user could connect something, an update is ready,
// or it is broken. Disabled / unavailable (state "off", no action) stays quiet.
export const needsAttention = (m) =>
  !!m && (!!m.canSignIn || !!m.canConnect || !!m.canApply || m.state === "error" || m.state === "warn");

export const isConnected = (m) => !!m && (!!m.canDisconnect || !!m.canSignOut);

// "attn" (look at me) beats "ok" (connected) beats "" (nothing to say).
export function rowDot(msgs) {
  if (msgs.some(needsAttention)) return "attn";
  return msgs.some(isConnected) ? "ok" : "";
}
