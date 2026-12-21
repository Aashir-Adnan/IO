// What Settings → Pair phone says, given GET /pair and the chosen address.
// Pure so it can be tested (tests/test_frontend_pair.py).
export function pairView(s, ip) {
  if (!s) return { state: "error", text: "Pairing is unavailable.", note: "", ip: null };
  const addrs = s.addresses || [];
  if (!addrs.length) {
    return {
      state: "none", ip: null, note: "",
      text: "This computer isn't on a network your phone could reach. Turn on Tailscale "
        + "(recommended) or join Wi-Fi, then reopen Settings.",
    };
  }
  const a = addrs.find((x) => x.ip === ip) || addrs[0];
  const note = a.kind === "tailscale"
    ? "Your phone needs Tailscale on, signed in to the same tailnet."
    : "Your phone must be on the same Wi-Fi. Away from home, use Tailscale instead.";
  if (a.listening) {
    return { state: "ready", ip: a.ip, note, text: `Your phone can reach IO at ${a.ip}.` };
  }
  if (s.pending_host === a.ip && s.needs_restart) {
    return {
      state: "restart", ip: a.ip, note,
      text: `Phone access at ${a.ip} is allowed. Close and reopen IO to turn it on.`,
    };
  }
  return {
    state: "allow", ip: a.ip, note,
    text: `IO only listens on this computer right now. Allow your phone to reach it at ${a.ip}? `
      + "IO makes a secret token first; anything without it is refused. "
      + "This takes effect the next time IO starts.",
  };
}
