// What Settings → Pair phone says, given GET /pair and the chosen address.
// Pure so it can be tested (tests/test_frontend_pair.py).
// Static fallback for getting the phone app; a plain link, IO makes no request to it.
export const PHONE_APP_URL = "https://github.com/Aashir-Adnan/IO/releases";
export const PHONE_APP_HINT = "The QR installs and pairs the IO app from this computer. If your phone can't reach it yet, get the app from GitHub:";

export const TAILSCALE_URL = "https://tailscale.com/download";

// One short line per state; the component shows the QR itself when "ready".
export function pairView(s, ip) {
  if (!s) return { state: "error", text: "Pairing is unavailable.", ip: null };
  const addrs = s.addresses || [];
  if (!addrs.length) {
    return { state: "none", ip: null, text: "Install Tailscale on this computer and your phone." };
  }
  const a = addrs.find((x) => x.ip === ip) || addrs[0];
  if (a.listening) return { state: "ready", ip: a.ip, text: "Scan with your phone's camera." };
  if (s.pending_host === a.ip && s.needs_restart) {
    return { state: "restart", ip: a.ip, text: "Restart IO to finish turning on phone access." };
  }
  return { state: "allow", ip: a.ip, text: "Phone access is off." };
}
