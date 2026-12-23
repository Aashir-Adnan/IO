// Settings → Pair phone. The QR (drawn server-side, inline SVG) appears only
// on an explicit click and hides again once the phone gets through, after the
// server's timeout, or when Settings closes. The token itself is never shown
// as text. Returns a cleanup for Settings.close().
import { pairView, PHONE_APP_URL, PHONE_APP_HINT } from "../pair.js";
import { checkSvg } from "../fx.js";

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

export function mountPair(box, ctx) {
  let status = null;
  let chosen = null;
  let qr = null;           // { svg, url, expires_in } while shown
  let done = "";           // "paired" | "expired" after a showing
  let poll = null;
  let note = "";

  const stopPoll = () => { clearInterval(poll); poll = null; };
  const hide = () => {
    stopPoll();
    if (qr) { qr = null; ctx.api.pairHide().catch(() => {}); }
  };
  const load = () => ctx.api.pair().then((s) => { status = s; paint(); })
    .catch(() => { status = null; paint(); });

  const act = async (b, fn) => {
    b.disabled = true;
    note = "";
    try { await fn(); } catch (e) { note = e.detail || String(e.message || e); }
    load();
  };

  function paint() {
    if (!box.isConnected) { hide(); return; }
    const v = pairView(status, chosen);
    chosen = v.ip;
    const addrs = (status && status.addresses) || [];
    const picker = addrs.length > 1 && !qr ? `
      <div class="pair-addrs" role="radiogroup" aria-label="Address">
        ${addrs.map((a) => `<label class="settings-row pair-addr">
          <span>${esc(a.label)} <span class="pair-ip">${esc(a.ip)}</span></span>
          <input type="radio" name="pair-addr" value="${esc(a.ip)}" ${a.ip === chosen ? "checked" : ""} />
        </label>`).join("")}
      </div>` : "";
    const remoteOn = status && (status.pending_host || !status.loopback_only);
    box.innerHTML = `
      ${picker}
      ${qr ? `
        <div class="pair-qr" aria-label="Pairing QR code">${qr.svg}</div>
        <p class="settings-note">Scan it with your phone's camera: it downloads the IO app from this
          computer and pairs it. Already installed? Scanning from IO → Settings → <b>Scan desktop QR</b> works too.
          Hides itself in ${Math.round(qr.expires_in / 60)} min.</p>`
      : `<p class="settings-note upd-msg">${done === "paired" ? `${checkSvg(16).replace("chk", "chk on")} Phone paired.` : esc(v.text)}</p>`}
      ${v.note && v.state !== "error" ? `<p class="settings-note">${esc(v.note)}</p>` : ""}
      ${done === "expired" && !qr ? '<p class="settings-note">The QR timed out. Show it again when your phone is ready.</p>' : ""}
      ${note ? `<p class="settings-note">${esc(note)}</p>` : ""}
      <p class="settings-note pair-get">${esc(PHONE_APP_HINT)}
        <a href="${esc(PHONE_APP_URL)}" target="_blank" rel="noopener">Get the phone app</a></p>
      <div class="upd-actions">
        ${v.state === "allow" ? '<button type="button" class="upd-btn primary" data-act="bind">Allow phone access</button>' : ""}
        ${v.state === "ready" && !qr ? '<button type="button" class="upd-btn primary" data-act="show">Show pairing QR</button>' : ""}
        ${qr ? '<button type="button" class="upd-btn" data-act="hide">Hide</button>' : ""}
        ${status && status.token_set && !qr ? '<button type="button" class="upd-btn" data-act="rotate">New token</button>' : ""}
        ${remoteOn && !qr ? '<button type="button" class="upd-btn" data-act="unbind">Stop phone access</button>' : ""}
      </div>`;

    box.querySelectorAll('input[name="pair-addr"]').forEach((r) => {
      r.onchange = () => { chosen = r.value; done = ""; paint(); };
    });
    const on = (name, fn) => {
      const b = box.querySelector(`[data-act="${name}"]`);
      if (b) b.onclick = () => fn(b);
    };
    on("bind", (b) => act(b, () => ctx.api.pairBind(chosen)));
    on("unbind", (b) => act(b, () => ctx.api.pairUnbind()));
    on("hide", () => { hide(); paint(); });
    on("show", (b) => act(b, async () => {
      qr = await ctx.api.pairShow(chosen);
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
    }));
    let armed = false;                       // two taps: it unpairs every phone
    on("rotate", (b) => {
      if (!armed) {
        armed = true;
        b.textContent = "Confirm: unpair every phone";
        setTimeout(() => { if (b.isConnected) { armed = false; b.textContent = "New token"; } }, 5000);
        return;
      }
      done = "";
      act(b, () => ctx.api.pairRotate());
    });
  }

  load();
  return hide;
}
