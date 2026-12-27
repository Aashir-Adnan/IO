import { icon } from "../vendor/icons.js";
import { panelIn, panelOut, fadeScrim } from "../motion.js";
import { CATEGORIES, toggle, rowDot } from "../settingsmap.js";
import { updateMessage } from "../updates.js";
import { syncMessage } from "../sync.js";
import { mountPair } from "./pair.js";
import { gmailMessage } from "../gmail.js";
import { driveMessage, DRIVE_STEPS } from "../drive.js";
import { mountImport } from "./importer.js";
import { mountVoiceStudio } from "./voicestudio.js";
import { mountVoiceTest } from "./voicetest.js";
import { mountWakeSettings } from "../wake.js";
import { esc } from "../widgets/util.js";

function mountAccount(box, ctx, report = () => {}) {
  let timer = null;
  const load = () => ctx.api.sync().then(paint).catch(() => paint(null));
  const paint = (s) => {
    const m = syncMessage(s);
    report(m);
    box.innerHTML = `
      ${m.where ? `<p class="settings-note">${esc(m.where)}</p>` : ""}
      <p class="settings-note upd-msg">${esc(m.text)}</p>
      <div class="upd-actions">
        ${m.canSignIn ? '<button type="button" class="upd-btn primary" data-act="in">Sign in with Google</button>' : ""}
        ${m.canSync ? `<button type="button" class="upd-btn" data-act="now" ${m.busy ? "disabled" : ""}>Sync now</button>` : ""}
        ${m.canSignOut ? '<button type="button" class="upd-btn" data-act="out">Sign out</button>' : ""}
      </div>`;
    const on = (act, fn) => {
      const b = box.querySelector(`[data-act="${act}"]`);
      if (b) b.onclick = async () => {
        b.disabled = true;
        try { await fn(); } catch { /* the next status shows the error */ }
        load();
      };
    };
    on("in", () => ctx.api.syncSignIn());
    on("out", () => ctx.api.syncSignOut());
    on("now", async () => { paint({ ...s, syncing: true }); await ctx.api.syncNow(); });
    ctx.setSync(s);
    clearTimeout(timer);
    if (m.busy && box.isConnected) timer = setTimeout(load, 1500);   // follow a sign-in / sync
  };
  load();
}

function mountGmail(box, ctx, report = () => {}) {
  let timer = null;
  const load = () => ctx.api.gmail().then(paint).catch(() => paint(null));
  const paint = (s) => {
    const m = gmailMessage(s);
    report(m);
    box.innerHTML = `
      <p class="settings-note upd-msg">${esc(m.text)}</p>
      <div class="upd-actions">
        ${m.canConnect ? `<button type="button" class="upd-btn primary" data-act="connect">${esc(m.connectLabel)}</button>` : ""}
        ${m.canDisconnect ? '<button type="button" class="upd-btn" data-act="disconnect">Disconnect Gmail</button>' : ""}
      </div>
      ${m.showGuide ? `<details class="drive-guide" open><summary>One-time setup (5 steps, free; the same client also serves Drive)</summary>
        <ol class="drive-steps">${DRIVE_STEPS.map((x, i) => `<li><span class="drive-n">${i + 1}</span>
          <div><b>${esc(x.title)}</b><span>${esc(x.body)}</span></div></li>`).join("")}</ol></details>` : ""}`;
    const on = (act, fn) => {
      const b = box.querySelector(`[data-act="${act}"]`);
      if (b) b.onclick = async () => {
        b.disabled = true;
        try { await fn(); } catch { /* the next status shows the error */ }
        load();
      };
    };
    on("connect", () => ctx.api.gmailConnect());
    on("disconnect", () => ctx.api.gmailDisconnect());
    clearTimeout(timer);
    if (m.busy && box.isConnected) timer = setTimeout(load, 1500);   // follow the browser sign-in
  };
  load();
}

function mountDrive(box, ctx, report = () => {}) {
  let timer = null;
  const load = () => ctx.api.drive().then(paint).catch(() => paint(null));
  const paint = (s) => {
    const m = driveMessage(s);
    report(m);
    box.innerHTML = `
      <div class="drive-head"><span class="drive-dot drive-${m.state}" aria-hidden="true"></span>
        <span class="drive-title">Google Drive files</span></div>
      <p class="settings-note upd-msg">${esc(m.text)}</p>
      <div class="upd-actions">
        ${m.canConnect ? `<button type="button" class="upd-btn primary" data-act="connect">${esc(m.connectLabel)}</button>` : ""}
        ${m.canDisconnect ? '<button type="button" class="upd-btn" data-act="disconnect">Disconnect Drive</button>' : ""}
      </div>
      ${m.showGuide ? `<details class="drive-guide"><summary>One-time setup (5 steps, free)</summary>
        <ol class="drive-steps">${DRIVE_STEPS.map((x, i) => `<li><span class="drive-n">${i + 1}</span>
          <div><b>${esc(x.title)}</b><span>${esc(x.body)}</span></div></li>`).join("")}</ol></details>` : ""}`;
    const on = (act, fn) => {
      const b = box.querySelector(`[data-act="${act}"]`);
      if (b) b.onclick = async () => {
        b.disabled = true;
        try { await fn(); } catch { /* the next status shows the error */ }
        load();
      };
    };
    on("connect", () => ctx.api.driveConnect());
    on("disconnect", () => ctx.api.driveDisconnect());
    clearTimeout(timer);
    if (m.busy && box.isConnected) timer = setTimeout(load, 1500);   // follow the browser sign-in
  };
  load();
}

function mountUpdates(box, ctx, report = () => {}) {
  const paint = (u, note = "") => {
    const m = updateMessage(u);
    report(m);
    const where = u && u.branch ? `${esc(u.branch)} @ ${esc(u.sha)} · ` : "";
    const when = u && u.checked_at ? new Date(u.checked_at * 1000).toLocaleString() : "not yet";
    const subjects = ((u && u.subjects) || []).map((s) => `<li>${esc(s)}</li>`).join("");
    box.innerHTML = `
      <p class="settings-note upd-msg" title="${where}last checked ${esc(when)}">${esc(m.text)}</p>
      ${subjects ? `<ul class="upd-list">${subjects}</ul>` : ""}
      ${m.blocked ? `<p class="settings-note">${esc(m.blocked)}</p>` : ""}
      ${note ? `<p class="settings-note">${esc(note)}</p>` : ""}
      <div class="upd-actions">
        <button type="button" class="upd-btn" data-act="check">Check now</button>
        ${m.canApply ? '<button type="button" class="upd-btn primary" data-act="apply">Update &amp; restart</button>' : ""}
      </div>`;
    box.querySelector('[data-act="check"]').onclick = async (e) => {
      e.currentTarget.disabled = true;
      try { const n = await ctx.api.update(true); ctx.setUpdate(n); paint(n); }
      catch (err) { paint(u, String(err.message || err)); }
    };
    const ap = box.querySelector('[data-act="apply"]');
    if (ap) {
      let armed = false;                     // two taps, like the memory browser's delete
      ap.onclick = async () => {
        if (!armed) {
          armed = true;
          ap.textContent = "Confirm: close IO and update";
          setTimeout(() => { armed = false; ap.textContent = "Update & restart"; }, 5000);
          return;
        }
        ap.disabled = true;
        try {
          await ctx.api.applyUpdate();
          box.insertAdjacentHTML("beforeend",
            '<p class="settings-note">Updating… IO will close and reopen shortly.</p>');
        } catch (err) { paint(u, err.detail || String(err.message || err)); }
      };
    }
  };
  ctx.api.update().then((u) => { ctx.setUpdate(u); paint(u); }).catch(() => paint(null));
}

// "Keep IO up to date automatically" (updates.auto_apply): applies at the next launch.
function mountAutoUpdate(box, ctx) {
  ctx.api.settingsConfig().then((b) => {
    const f = b.fields.find((x) => x.key === "updates.auto_apply");
    if (!f) return;
    box.innerHTML = `<label class="cfg-row"><span class="cfg-l">${esc(f.label)}<small>${esc(f.help)}</small></span>
      <input type="checkbox" class="cfg-switch" ${f.value ? "checked" : ""} /></label>`;
    box.querySelector("input").onchange = (e) => {
      ctx.api.saveSettingsConfig({ "updates.auto_apply": e.target.checked }).catch(() => { e.target.checked = !e.target.checked; });
    };
  }).catch(() => {});
}

// IO configuration: whitelisted config options (server-checked), saved to
// config.local.toml; they apply the next time IO opens.
function mountConfig(box, ctx) {
  const paint = (body, note = "") => {
    const groups = [];
    for (const f of body.fields) {
      let g = groups.find((x) => x.name === f.group);
      if (!g) groups.push(g = { name: f.group, fields: [] });
      g.fields.push(f);
    }
    const control = (f) => {
      if (f.kind === "bool") {
        return `<input type="checkbox" class="cfg-switch" data-key="${esc(f.key)}" ${f.value ? "checked" : ""} />`;
      }
      if (f.kind === "choice") {
        return `<select class="cfg-select" data-key="${esc(f.key)}">${
          f.choices.map((c) => `<option value="${esc(c)}" ${c === f.value ? "selected" : ""}>${esc(c)}</option>`).join("")
        }</select>`;
      }
      return `<input type="text" class="cfg-text" data-key="${esc(f.key)}" value="${esc(f.value)}" spellcheck="false" />`;
    };
    box.innerHTML = `
      ${body.restart_needed ? '<p class="cfg-banner">Saved. These changes apply the next time IO opens.</p>' : ""}
      ${note ? `<p class="cfg-banner bad">${esc(note)}</p>` : ""}
      ${groups.map((g) => `
        <section class="settings-sec">
          <div class="settings-sec-h">${esc(g.name)}</div>
          ${g.fields.map((f) => `
            <label class="cfg-row">
              <span class="cfg-l">${esc(f.label)}${f.help ? `<small>${esc(f.help)}</small>` : ""}</span>
              ${control(f)}
            </label>`).join("")}
        </section>`).join("")}`;
    const save = async (key, value) => {
      try { paint(await ctx.api.saveSettingsConfig({ [key]: value })); }
      catch (err) { paint(body, err.detail || String(err.message || err)); }
    };
    box.querySelectorAll(".cfg-switch").forEach((i) => { i.onchange = () => save(i.dataset.key, i.checked); });
    box.querySelectorAll(".cfg-select").forEach((i) => { i.onchange = () => save(i.dataset.key, i.value); });
    box.querySelectorAll(".cfg-text").forEach((i) => {
      i.onchange = () => save(i.dataset.key, i.value.trim());
      i.onkeydown = (e) => { if (e.key === "Enter") i.blur(); };
    });
  };
  box.innerHTML = '<p class="settings-note">Loading…</p>';
  ctx.api.settingsConfig().then((b) => paint(b))
    .catch(() => { box.innerHTML = '<p class="settings-note">Couldn\'t load the configuration.</p>'; });
}

// Settings: a short list of collapsed categories (settingsmap.js); one open at a
// time. Heavy parts mount the first time their category opens (the pairing QR
// only exists while Phone is open); the status sources (sync, Gmail, Drive,
// updates) load up front so a closed row can show its dot.
export function Settings(el, scrim, ctx) {
  let unpair = null;                  // hides a showing pairing QR when Phone closes
  let openId = null;
  let pendingFile = null;   // an export dropped into chat, handed to Import
  let mounted = new Set();
  let dots = {};            // category id -> { source: status message }
  const report = (id, src) => (m) => {
    (dots[id] ||= {})[src] = m;
    const d = el.querySelector(`[data-cat="${id}"] .set-dot`);
    if (d) d.dataset.s = rowDot(Object.values(dots[id]));
  };

  const content = {
    account: () => `
      <div class="settings-account"></div>
      <div class="set-sub">Gmail</div><div class="settings-gmail"></div>
      <div class="settings-drive"></div>`,
    voice: (s) => `
      <label class="settings-row"><span>Speak replies aloud</span>
        <select id="set-speak">${[["voice", "After voice input"], ["always", "Always (typed too)"], ["never", "Never"]]
          .map(([v, t]) => `<option value="${v}"${s.autoSpeak === v ? " selected" : ""}>${t}</option>`).join("")}</select></label>
      ${s.voiceOk ? "" : `<p class="settings-note">${esc(s.voiceReason || "Speech input isn't ready.")}</p>`}
      <div class="settings-voice-test"></div>
      <div class="settings-voice-studio"></div>
      <div class="set-sub">Hey IO</div><div class="settings-wake"></div>`,
    import: () => '<div class="settings-import"></div>',
    phone: () => '<div class="settings-pair"></div>',
    updates: () => '<div class="settings-autoupdate"></div><div class="settings-updates"></div>',
    advanced: () => '<div class="settings-config"></div>',
  };
  // Mounted on first open (cheap to open, no work for rows nobody looks at).
  const lazy = {
    voice: (b) => {
      b.querySelector("#set-speak").onchange = (e) => {
        ctx.store.set({ autoSpeak: e.target.value });
      };
      mountVoiceStudio(b.querySelector(".settings-voice-studio"), ctx);
      mountVoiceTest(b.querySelector(".settings-voice-test"), ctx);
      mountWakeSettings(b.querySelector(".settings-wake"), ctx);
    },
    import: (b) => { mountImport(b.querySelector(".settings-import"), ctx, { file: pendingFile }); pendingFile = null; },
    advanced: (b) => mountConfig(b.querySelector(".settings-config"), ctx),
  };

  function setOpen(id) {
    const prev = openId;
    openId = id;
    if (prev === "phone" && id !== "phone" && unpair) { unpair(); unpair = null; }
    el.querySelectorAll(".set-cat").forEach((c) => {
      const on = c.dataset.cat === id;
      c.classList.toggle("open", on);
      c.querySelector(".set-row").setAttribute("aria-expanded", on);
      c.querySelector(".set-collapse").inert = !on;
    });
    if (!id) return;
    const b = el.querySelector(`[data-cat="${id}"] .set-content`);
    if (id === "phone" && !unpair) unpair = mountPair(b.querySelector(".settings-pair"), ctx);
    if (lazy[id] && !mounted.has(id)) { mounted.add(id); lazy[id](b); }
  }

  function render() {
    const s = ctx.store.get();
    mounted = new Set();
    dots = {};
    el.innerHTML = `
      <header class="settings-head">
        <h2>Settings</h2>
        <button class="settings-close" aria-label="Close">${icon("x", { size: 16 })}</button>
      </header>
      <div class="settings-body set-list">
        ${CATEGORIES.map((c) => `
          <section class="set-cat" data-cat="${c.id}" ${c.id === "phone" ? 'data-tour="pair"' : ""}>
            <button type="button" class="set-row" aria-expanded="false" aria-controls="set-p-${c.id}">
              <span class="set-ico">${icon(c.icon, { size: 20 })}</span>
              <span class="set-name">${esc(c.label)}</span>
              <span class="set-dot" data-s="" aria-hidden="true"></span>
              <span class="set-chev mo-chev">${icon("chevronRight", { size: 16 })}</span>
            </button>
            <div class="mo-collapse set-collapse" id="set-p-${c.id}" inert>
              <div class="mo-collapse-in"><div class="set-content">${content[c.id](s)}</div></div>
            </div>
          </section>`).join("")}
        <button type="button" class="set-row set-action" data-act="tour">
          <span class="set-ico">${icon("play", { size: 20 })}</span>
          <span class="set-name">Replay walkthrough</span>
        </button>
      </div>`;
    el.querySelector(".settings-close").onclick = close;
    el.querySelector('[data-act="tour"]').onclick = () => {
      close();
      ctx.goto("standby");
      ctx.startTour && ctx.startTour();
    };
    el.querySelectorAll(".set-cat .set-row").forEach((b) => {
      b.onclick = () => setOpen(toggle(openId, b.closest(".set-cat").dataset.cat));
    });
    const q = (cls) => el.querySelector(cls);
    mountAccount(q(".settings-account"), ctx, report("account", "sync"));
    mountGmail(q(".settings-gmail"), ctx, report("account", "gmail"));
    mountDrive(q(".settings-drive"), ctx, report("account", "drive"));
    mountAutoUpdate(q(".settings-autoupdate"), ctx);
    mountUpdates(q(".settings-updates"), ctx, report("updates", "update"));
    if (!s.voiceOk) { const d = q('[data-cat="voice"] .set-dot'); if (d) d.dataset.s = "attn"; }
    setOpen(openId);
  }

  // Motion: shared helpers in motion.js (panel slide, scrim fade, row rise).
  let seq = 0;
  function open(section) {
    seq++;
    el.getAnimations().forEach((a) => a.cancel());
    if (typeof section === "string") tab = "settings";    // "gmail" | "drive": the Account & sync block
    render();
    el.hidden = false;
    scrim.hidden = false;
    el.classList.add("in");
    fadeScrim(scrim, true);
    panelIn(el);
    if (typeof section === "string") el.querySelector(`.settings-${section}`)?.scrollIntoView({ block: "center" });
  }
  function close() {
    if (unpair) { unpair(); unpair = null; }
    const mine = ++seq;
    fadeScrim(scrim, false).then(() => { if (mine === seq) scrim.hidden = true; });
    panelOut(el).then(() => {
      if (mine !== seq) return;            // reopened meanwhile
      el.classList.remove("in");
      el.hidden = true;
      openId = null;
    });
  }
  function toggleSheet() { el.hidden ? open() : close(); }
  // Open straight on Import, optionally with a file dropped elsewhere.
  function openImport(file = null) {
    pendingFile = file;
    openId = "import";
    if (el.hidden) open(); else { render(); }
  }

  // Open a category ("settings" = the plain list). Opens the sheet if closed,
  // otherwise just switches (the walkthrough steps through without re-sliding).
  function show(t) {
    openId = CATEGORIES.some((c) => c.id === t) ? t : null;
    if (el.hidden) open(); else setOpen(openId);
  }

  scrim.addEventListener("click", close);
  return { open, close, toggle: toggleSheet, openImport, show };
}
