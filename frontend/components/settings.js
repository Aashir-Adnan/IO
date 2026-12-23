import { icon } from "../vendor/icons.js";
import { panelIn, panelOut } from "../motion.js";
import { mountFolders } from "../views/library.js";
import { updateMessage } from "../updates.js";
import { syncMessage } from "../sync.js";
import { mountPair } from "./pair.js";
import { gmailMessage } from "../gmail.js";
import { driveMessage, DRIVE_STEPS } from "../drive.js";
import { mountImport } from "./importer.js";
import { mountVoiceStudio } from "./voicestudio.js";
import { mountVoiceTest } from "./voicetest.js";
import { mountWakeSettings } from "../wake.js";

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function mountAccount(box, ctx) {
  let timer = null;
  const load = () => ctx.api.sync().then(paint).catch(() => paint(null));
  const paint = (s) => {
    const m = syncMessage(s);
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

function mountGmail(box, ctx) {
  let timer = null;
  const load = () => ctx.api.gmail().then(paint).catch(() => paint(null));
  const paint = (s) => {
    const m = gmailMessage(s);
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

function mountDrive(box, ctx) {
  let timer = null;
  const load = () => ctx.api.drive().then(paint).catch(() => paint(null));
  const paint = (s) => {
    const m = driveMessage(s);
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

function mountUpdates(box, ctx) {
  const paint = (u, note = "") => {
    const m = updateMessage(u);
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

// Account panel (bottom-left button): settings + IO configuration.
export function Settings(el, scrim, ctx) {
  let unpair = null;                  // hides a showing pairing QR on close
  let tab = "settings";
  let pendingFile = null;   // an export dropped into chat, handed to the Import tab
  function render() {
    const s = ctx.store.get();
    el.innerHTML = `
      <header class="settings-head">
        <h2>Account</h2>
        <button class="settings-close" aria-label="Close">${icon("x", { size: 16 })}</button>
      </header>
      <div class="acct-tabs" role="tablist">
        <button type="button" role="tab" data-tab="settings" class="${tab === "settings" ? "on" : ""}">Settings</button>
        <button type="button" role="tab" data-tab="config" class="${tab === "config" ? "on" : ""}">IO configuration</button>
        <button type="button" role="tab" data-tab="import" class="${tab === "import" ? "on" : ""}">Import</button>
      </div>
      <div class="settings-body settings-config" ${tab === "config" ? "" : "hidden"}></div>
      <div class="settings-body settings-import" ${tab === "import" ? "" : "hidden"}></div>
      <div class="settings-body" ${tab === "settings" ? "" : "hidden"}>
        <section class="settings-sec">
          <div class="settings-sec-h">Voice</div>
          <label class="settings-row">
            <span>Speak replies aloud</span>
            <input type="checkbox" id="set-speak" ${s.autoSpeak !== "never" ? "checked" : ""} />
          </label>
          ${s.voiceOk ? "" : `<p class="settings-note">${esc(s.voiceReason || "Speech input isn't ready.")}</p>`}
          <div class="settings-voice-test"></div>
          <div class="settings-voice-studio"></div>
        </section>
        <section class="settings-sec">
          <div class="settings-sec-h">Hey IO</div>
          <div class="settings-wake"></div>
        </section>
        <section class="settings-sec">
          <div class="settings-sec-h">Account &amp; sync</div>
          <div class="settings-account"></div>
          <div class="settings-gmail"></div>
          <div class="settings-drive"></div>
        </section>
        <section class="settings-sec" data-tour="pair">
          <div class="settings-sec-h">Pair phone</div>
          <div class="settings-pair"></div>
        </section>
        <section class="settings-sec">
          <div class="settings-sec-h">Updates</div>
          <div class="settings-autoupdate"></div>
          <div class="settings-updates"></div>
        </section>
        <section class="settings-sec">
          <div class="settings-sec-h">Folders IO can read</div>
          <div class="settings-folders"></div>
        </section>
        <section class="settings-sec">
          <div class="settings-sec-h">Walkthrough</div>
          <p class="settings-note">A short tour of what IO can do.</p>
          <div class="upd-actions">
            <button type="button" class="upd-btn" data-act="tour">Replay walkthrough</button>
          </div>
        </section>
      </div>`;

    el.querySelector(".settings-close").onclick = close;
    el.querySelector("#set-speak").onchange = (e) => {
      ctx.store.set({ autoSpeak: e.target.checked ? "always" : "never" });
    };


    el.querySelector('[data-act="tour"]').onclick = () => {
      close();
      ctx.goto("standby");
      ctx.startTour && ctx.startTour();
    };
    el.querySelectorAll("[data-tab]").forEach((b) => {
      b.onclick = () => { tab = b.dataset.tab; render(); };
    });
    if (tab === "config") mountConfig(el.querySelector(".settings-config"), ctx);
    if (tab === "import") {
      mountImport(el.querySelector(".settings-import"), ctx, { file: pendingFile });
      pendingFile = null;
    }
    mountVoiceStudio(el.querySelector(".settings-voice-studio"), ctx);
    mountVoiceTest(el.querySelector(".settings-voice-test"), ctx);
    mountWakeSettings(el.querySelector(".settings-wake"), ctx);
    mountFolders(el.querySelector(".settings-folders"), ctx);
    mountAccount(el.querySelector(".settings-account"), ctx);
    mountGmail(el.querySelector(".settings-gmail"), ctx);
    mountDrive(el.querySelector(".settings-drive"), ctx);
    mountAutoUpdate(el.querySelector(".settings-autoupdate"), ctx);
    mountUpdates(el.querySelector(".settings-updates"), ctx);
    unpair = mountPair(el.querySelector(".settings-pair"), ctx);
  }

  // Kinetic-type motion (motion.js): slides in, the heading cascades, the
  // sections rise; closing slides it back out.
  let seq = 0;
  function open(section) {
    seq++;
    el.getAnimations().forEach((a) => a.cancel());
    if (typeof section === "string") tab = "settings";    // "gmail" | "drive": the Account & sync block
    render();
    el.hidden = false;
    scrim.hidden = false;
    el.classList.add("in");
    panelIn(el);
    if (typeof section === "string") el.querySelector(`.settings-${section}`)?.scrollIntoView({ block: "center" });
  }
  function close() {
    if (unpair) { unpair(); unpair = null; }
    const mine = ++seq;
    scrim.hidden = true;
    panelOut(el).then(() => {
      if (mine !== seq) return;            // reopened meanwhile
      el.classList.remove("in");
      el.hidden = true;
    });
  }
  function toggle() { el.hidden ? open() : close(); }
  // Open straight on Import, optionally with a file dropped elsewhere.
  function openImport(file = null) {
    tab = "import";
    pendingFile = file;
    open();
  }

  // Show a tab: opens the panel, or just switches tab if it's already open
  // (the walkthrough steps through tabs without replaying the slide-in).
  function show(t) {
    tab = t;
    if (el.hidden) open(); else render();
  }

  scrim.addEventListener("click", close);
  return { open, close, toggle, openImport, show };
}
