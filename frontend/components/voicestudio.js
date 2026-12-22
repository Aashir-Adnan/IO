// Voice studio (Settings → Voice): IO speaks with Kokoro. Pick one of four
// voices, set speed and volume, hear a sample or your own test line, then Save.
// The server owns every range and rule (speak/studio.py); this renders what
// /voice/studio describes.
import { lengthStatus } from "../speech.js";

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
const fmt = (v) => String(Number(Number(v).toFixed(2)));

export function mountVoiceStudio(box, ctx) {
  let st = null;            // /voice/studio
  let draft = {};           // speed / volume / voice (unsaved)
  let text = "";
  let busy = null;          // "test" | voice id (a sample) | null
  let saved = "", note = null, poll = null;

  const dirty = () => JSON.stringify(draft) !== JSON.stringify(st.settings);
  const spec = (k) => st.specs.find((s) => s.key === k);
  const ready = () => st.kokoro.ready;

  function load() {
    return ctx.api.voiceStudio().then((s) => {
      st = s; draft = { ...s.settings }; text = text || s.presets[0].text; paint(); followDownload();
    }).catch(() => { box.innerHTML = '<p class="settings-note">Couldn\'t load the voice studio.</p>'; });
  }

  function activeLine() {
    return ready() ? `Replies use ${st.active.name}.` : "Voice needs a one-time download.";
  }

  function downloadPanel() {
    const k = st.kokoro;
    if (k.state === "downloading") {
      const pct = k.total ? Math.round((100 * k.done) / k.total) : 0;
      return `<div class="vs-dl"><div class="vs-bar"><i style="width:${pct}%"></i></div>
        <p class="settings-note">Downloading… ${(k.done / 1e6).toFixed(0)} of ${(k.total / 1e6).toFixed(0)} MB</p></div>`;
    }
    if (k.state === "error") {
      return `<div class="vs-dl"><p class="settings-note vs-bad">${esc(k.error || "The download failed.")}</p>
        <div class="upd-actions"><button type="button" class="upd-btn" data-act="dl">Try again</button></div></div>`;
    }
    if (!k.ready) {
      return `<div class="vs-dl"><p class="settings-note">One download of about ${k.size_mb} MB from Hugging Face,
        checked against a fixed checksum. Nothing about you is sent, and everything runs on this computer afterwards.
        Until then IO answers in text.</p>
        <div class="upd-actions"><button type="button" class="upd-btn primary" data-act="dl">Download voice</button></div></div>`;
    }
    return "";
  }

  function voiceCards() {
    return st.voices.map((v) => `
      <div class="vs-voice ${draft.kokoro_voice === v.id ? "on" : ""}">
        <label><input type="radio" name="vs-voice" value="${esc(v.id)}" ${draft.kokoro_voice === v.id ? "checked" : ""} />
          <span><b>${esc(v.name)}</b> <em>${esc(v.accent)} ${esc(v.gender)}</em><small>${esc(v.blurb)}</small></span></label>
        <button type="button" class="upd-btn" data-sample="${esc(v.id)}" ${busy || !ready() ? "disabled" : ""}>${busy === v.id ? "Playing…" : "Play sample"}</button>
      </div>`).join("");
  }

  function slider(s) {
    const v = draft[s.key];
    return `<label class="vs-row vs-slide"><span>${esc(s.label)}</span>
      <span class="vs-ctl"><input type="range" data-k="${s.key}" min="${s.min}" max="${s.max}" step="${s.step}" value="${v}" />
      <output data-o="${s.key}">${fmt(v)}${esc(s.unit)}</output></span></label>`;
  }

  function paint() {
    const len = lengthStatus(text, st.max_chars);
    const msg = note ? note.text : len.over ? len.message : saved || (dirty() ? "Unsaved changes. Play to hear them, Save to use them." : "");
    const bad = (note && note.bad) || len.over;
    box.innerHTML = `
      <div class="vs">
        <p class="vs-active">${esc(activeLine())}</p>
        ${downloadPanel()}
        <div class="vs-voices">${voiceCards()}</div>
        <div class="vs-sliders">${st.specs.filter((s) => s.kind === "float").map(slider).join("")}</div>
        <div class="vs-test">
          <div class="vs-presets">${st.presets.map((p, i) => `<button type="button" data-preset="${i}">${esc(p.name)}</button>`).join("")}</div>
          <textarea class="vs-text" rows="4" spellcheck="false" aria-label="Test line">${esc(text)}</textarea>
          <p class="settings-note vs-count ${len.over ? "vs-bad" : ""}">${len.chars.toLocaleString("en-US")} / ${st.max_chars.toLocaleString("en-US")}</p>
          <div class="upd-actions">
            <button type="button" class="upd-btn primary" data-act="play" ${busy || !ready() || len.over || !text.trim() ? "disabled" : ""}>${busy === "test" ? "Playing…" : "Play"}</button>
            ${busy ? '<button type="button" class="upd-btn" data-act="stop">Stop</button>' : ""}
            <button type="button" class="upd-btn" data-act="save" ${!dirty() ? "disabled" : ""}>Save</button>
            <button type="button" class="upd-btn" data-act="reset">Reset to default</button>
          </div>
          <p class="settings-note ${bad ? "vs-bad" : ""}">${esc(msg)}</p>
        </div>
      </div>`;
    wire();
  }

  function wire() {
    box.querySelectorAll("input[name=vs-voice]").forEach((r) => {
      r.onchange = () => { draft.kokoro_voice = r.value; saved = ""; note = null; paint(); };
    });
    box.querySelectorAll("input[type=range]").forEach((r) => {
      r.oninput = () => {
        draft[r.dataset.k] = Number(r.value);
        box.querySelector(`[data-o="${r.dataset.k}"]`).textContent = fmt(r.value) + spec(r.dataset.k).unit;
        saved = ""; note = null;
        box.querySelector('[data-act="save"]').disabled = !dirty();
      };
    });
    const ta = box.querySelector(".vs-text");
    ta.oninput = () => {
      text = ta.value;
      const len = lengthStatus(text, st.max_chars);        // live count; Play locks when over
      const count = box.querySelector(".vs-count");
      count.textContent = `${len.chars.toLocaleString("en-US")} / ${st.max_chars.toLocaleString("en-US")}`;
      count.classList.toggle("vs-bad", len.over);
      box.querySelector('[data-act="play"]').disabled = !!busy || !ready() || len.over || !text.trim();
      note = null;
      const m = box.querySelector(".vs-test > .settings-note:last-child");
      m.textContent = len.over ? len.message : ""; m.classList.toggle("vs-bad", len.over);
    };
    box.querySelectorAll("[data-preset]").forEach((b) => { b.onclick = () => { text = st.presets[b.dataset.preset].text; note = null; paint(); }; });
    box.querySelectorAll("[data-sample]").forEach((b) => { b.onclick = () => speak(st.sample_text, b.dataset.sample, b.dataset.sample); });
    const act = (n, fn) => { const b = box.querySelector(`[data-act="${n}"]`); if (b) b.onclick = fn; };
    act("play", () => speak(text, draft.kokoro_voice, "test"));
    act("stop", () => { ctx.speech.stop(); });
    act("save", save);
    act("reset", () => { draft = Object.fromEntries(st.specs.map((s) => [s.key, s.default])); saved = ""; note = null; paint(); });
    act("dl", () => ctx.api.kokoroDownload().then((k) => { st.kokoro = k; paint(); followDownload(); })
      .catch((e) => { note = { text: e.detail || String(e.message || e), bad: true }; paint(); }));
  }

  // Play `what` in `voice` with the unsaved speed/volume. A sample never changes the selection.
  async function speak(what, voice, who) {
    busy = who; note = null; saved = ""; paint();
    try {
      const r = await ctx.speech.play("/voice/studio/preview",
        { text: what, settings: { ...draft, kokoro_voice: voice } },
        { onFirstAudio: (ms) => { note = { text: `Started after ${(ms / 1000).toFixed(1)}s…` }; if (box.isConnected) paint(); } });
      if (r) note = { text: `${r.seconds}s of speech${r.first_audio_seconds ? `, first words after ${r.first_audio_seconds}s` : ""}.` };
    } catch (e) {
      note = { text: e.detail || String(e.message || e), bad: true };
      if (e.status === 409) { load(); return; }
    }
    busy = null;
    if (box.isConnected) paint();
  }

  async function save() {
    try {
      st = await ctx.api.voiceStudioSave(draft);
      draft = { ...st.settings }; note = null;
      saved = "Saved. IO speaks with this voice from now on.";
    } catch (e) { note = { text: e.detail || String(e.message || e), bad: true }; }
    paint(); followDownload();
  }

  // While the voice downloads, follow it (progress, then ready or the error).
  function followDownload() {
    clearTimeout(poll);
    if (!st || st.kokoro.state !== "downloading" || !box.isConnected) return;
    poll = setTimeout(async () => {
      try { st.kokoro = (await ctx.api.voiceStudio()).kokoro; } catch { /* retry next tick */ }
      if (!box.isConnected) return;
      const dl = box.querySelector(".vs-dl");
      if (st.kokoro.state === "downloading" && dl) {
        const pct = st.kokoro.total ? Math.round((100 * st.kokoro.done) / st.kokoro.total) : 0;
        dl.querySelector(".vs-bar i").style.width = `${pct}%`;
        dl.querySelector(".settings-note").textContent =
          `Downloading… ${(st.kokoro.done / 1e6).toFixed(0)} of ${(st.kokoro.total / 1e6).toFixed(0)} MB`;
      } else paint();
      followDownload();
    }, 700);
  }

  box.innerHTML = '<p class="settings-note">Loading the voice studio…</p>';
  load();
  return () => { ctx.speech.stop(); clearTimeout(poll); };
}
