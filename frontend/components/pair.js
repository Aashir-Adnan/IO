// Settings → Pair phone. Opening it draws the QR at once (server-side inline
// SVG) when the phone can reach this computer; otherwise one line + the one
// button that fixes it. The token is never shown. The QR hides when Settings
// closes or the server's timeout passes. Returns a cleanup for Settings.close().
import { pairView, PHONE_APP_URL, TAILSCALE_URL } from "../pair.js";
import { checkSvg } from "../fx.js";

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

export function mountPair(box, ctx) {
  let status = null;
  let qr = null;           // { svg, url, expires_in } while shown
  let done = "";           // "paired" | "expired" after a showing
  let poll = null;
  let note = "";
  let busy = false;

  const stopPoll = () => { clearInterval(poll); poll = null; };
  const hide = () => {
    stopPoll();
    if (qr) { qr = null; ctx.api.pairHide().catch(() => {}); }
  };
  const load = () => ctx.api.pair().then((s) => { status = s; paint(); })
    .catch(() => { status = null; paint(); });

  const act = async (fn) => {
    note = "";
    try { await fn(); } catch (e) { note = e.detail || String(e.message || e); }
    load();
  };

  async function show(ip) {
    if (busy) return;
    busy = true;
    try {
      qr = await ctx.api.pairShow(ip);
      done = "";
      stopPoll();
      poll = setInterval(async () => {
        if (!box.isConnected) { hide(); return; }
        let st;
        try { st = await ctx.api.pairStatus(); } catch { return; }
        if (st.paired || st.expired || !st.open) {
          done = st.paired ? "paired" : "expired";
          stopPoll();
          qr = null;
          paint();
        }
      }, 1500);
    } catch (e) { note = e.detail || String(e.message || e); }
    busy = false;
    paint();
  }

  function paint() {
    if (!box.isConnected) { hide(); return; }
    const v = pairView(status, null);
    // Ready and nothing shown yet (first open): draw the QR without a click.
    if (v.state === "ready" && !qr && !done && !busy && !note) { show(v.ip); }
    const remoteOn = status && (status.pending_host || !status.loopback_only);
    const line = qr ? v.text : done === "paired" ? "" : v.state === "ready" ? "" : v.text;
    const stat = qr ? "Waiting…" : done === "paired" ? `${checkSvg(16).replace("chk", "chk on")} Paired` : "";
    box.innerHTML = `
      ${qr ? `<div class="pair-qr" aria-label="Pairing QR code">${qr.svg}</div>` : ""}
      ${line ? `<p class="settings-note">${esc(line)}</p>` : ""}
      ${stat ? `<p class="settings-note upd-msg">${qr ? esc(stat) : stat}</p>` : ""}
      ${note ? `<p class="settings-note">${esc(note)}</p>` : ""}
      <div class="upd-actions">
        ${v.state === "allow" ? '<button type="button" class="upd-btn primary" data-act="bind">Allow phone access</button>' : ""}
        ${v.state === "none" ? `<a class="upd-btn primary" href="${esc(TAILSCALE_URL)}" target="_blank" rel="noopener">Get Tailscale</a>` : ""}
        ${v.state === "ready" && !qr && done ? `<button type="button" class="upd-btn primary" data-act="show">${done === "paired" ? "Pair another phone" : "Expired, tap to refresh"}</button>` : ""}
      </div>
      ${status && (status.token_set || remoteOn) ? `<details class="pair-more"><summary>More</summary>
        <p class="settings-note"><a href="${esc(PHONE_APP_URL)}" target="_blank" rel="noopener">Get the phone app</a></p>
        <div class="upd-actions">
          ${status.token_set ? '<button type="button" class="upd-btn" data-act="rotate">Unpair every phone</button>' : ""}
          ${remoteOn ? '<button type="button" class="upd-btn" data-act="unbind">Stop phone access</button>' : ""}
        </div></details>` : ""}`;

    const on = (name, fn) => {
      const b = box.querySelector(`[data-act="${name}"]`);
      if (b) b.onclick = () => { b.disabled = true; fn(); };
    };
    on("bind", () => act(() => ctx.api.pairBind(v.ip)));
    on("unbind", () => { hide(); done = ""; act(() => ctx.api.pairUnbind()); });
    on("show", () => show(v.ip));
    let armed = false;                       // two taps: it unpairs every phone
    const r = box.querySelector('[data-act="rotate"]');
    if (r) r.onclick = () => {
      if (!armed) {
        armed = true;
        r.textContent = "Tap again to confirm";
        setTimeout(() => { if (r.isConnected) { armed = false; r.textContent = "Unpair every phone"; } }, 5000);
        return;
      }
      hide(); done = "";
      act(() => ctx.api.pairRotate());
    };
  }

  load();
  return hide;
}
