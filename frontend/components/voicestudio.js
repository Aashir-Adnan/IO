// Voice studio (Settings → Voice): pick a voice, tune it, hear it with the
// unsaved settings, then Save. The server owns every range and rule
// (speak/studio.py); this only renders what /voice/studio describes.

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

const PRESETS = [
  ["Greeting", "Good morning. I looked through your calendar and nothing is clashing today, so you can take your time."],
  ["Long paragraph", "Here is how the week looks. On Monday you have the planning call in the morning and a dentist appointment after lunch. Tuesday is mostly clear, which is a good moment to finish the report, although Priya asked whether you could look over her slides before Wednesday, when the whole team meets at ten. Thursday and Friday are quiet, and I have not found anything that needs you urgently."],
  ["Names & numbers", "Doctor Rivera moved your appointment to Thursday at 14:30. The invoice from Marlowe & Sons is $1,250, due on the 3rd, and Q3 is up 12 percent."],
];

const fmt = (v) => String(Number(Number(v).toFixed(2)));

export function mountVoiceStudio(box, ctx) {
  let st = null;            // /voice/studio
  let draft = {};           // the controls (unsaved)
  let text = PRESETS[0][1];
  let busy = false, saved = "", note = null, audio = null, poll = null;

  const dirty = () => JSON.stringify(draft) !== JSON.stringify(st.settings);
  const specs = () => st.specs.filter((s) => s.engines.includes(draft.engine));
  const spec = (k) => st.specs.find((s) => s.key === k);

  function stop() { if (audio) { audio.pause(); audio = null; } }
  function load() {
    return ctx.api.voiceStudio().then((s) => { st = s; draft = { ...s.settings }; paint(); followDownload(); })
      .catch(() => { box.innerHTML = '<p class="settings-note">Couldn\'t load the voice studio.</p>'; });
  }

  function activeLine() {
    const a = st.active;
    const name = a.engine === "kokoro" ? (st.kokoro_voices.find((v) => v.id === a.voice) || { label: a.voice }).label : a.voice;
    const fallback = a.engine === "kokoro" && !st.kokoro.ready[st.settings.kokoro_model];
    return fallback
      ? `Replies are using Kokoro as soon as it's downloaded; until then they use Piper.`
      : `Replies use ${a.engine === "kokoro" ? "Kokoro" : "Piper"} · ${name}`;
  }

  function voicePicker() {
    if (draft.engine === "piper") {
      return `<label class="vs-row"><span>Voice</span><select data-k="tts_voice">${
        st.piper_voices.map((v) => `<option value="${esc(v.id)}" ${v.id === draft.tts_voice ? "selected" : ""}>${esc(v.id)}${v.installed ? "" : " (downloads when used)"}</option>`).join("")
      }</select></label>`;
    }
    const opts = (cur, none) => (none ? `<option value="" ${cur === "" ? "selected" : ""}>None</option>` : "") +
      st.kokoro_voices.map((v) => `<option value="${esc(v.id)}" ${v.id === cur ? "selected" : ""}>${esc(v.label)}</option>`).join("");
    return `
      <label class="vs-row"><span>Voice</span><select data-k="kokoro_voice">${opts(draft.kokoro_voice, false)}</select></label>
      <label class="vs-row"><span>Blend with<small>${esc(spec("kokoro_voice_b").help)}</small></span><select data-k="kokoro_voice_b">${opts(draft.kokoro_voice_b, true)}</select></label>`;
  }

  function slider(s) {
    if (s.key === "kokoro_mix" && !draft.kokoro_voice_b) return "";
    const v = draft[s.key];
    return `<label class="vs-row vs-slide">
      <span>${esc(s.label)}${s.help ? `<small>${esc(s.help)}</small>` : ""}</span>
      <span class="vs-ctl"><input type="range" data-k="${s.key}" min="${s.min}" max="${s.max}" step="${s.step}" value="${v}" />
      <output data-o="${s.key}">${fmt(v)}${esc(s.unit)}</output></span></label>`;
  }

  function downloadPanel() {
    if (draft.engine !== "kokoro") return "";
    const k = st.kokoro, m = draft.kokoro_model;
    const mb = (b) => (b / 1e6).toFixed(0);
    if (k.state === "downloading") {
      const pct = k.total ? Math.round((100 * k.done) / k.total) : 0;
      return `<div class="vs-dl"><div class="vs-bar"><i style="width:${pct}%"></i></div>
        <p class="settings-note">Downloading Kokoro… ${mb(k.done)} of ${mb(k.total)} MB</p></div>`;
    }
    if (k.state === "error") {
      return `<div class="vs-dl"><p class="settings-note vs-bad">${esc(k.error || "The download failed.")}</p>
        <div class="upd-actions"><button type="button" class="upd-btn" data-act="dl">Try again</button></div></div>`;
    }
    if (!k.ready[m]) {
      return `<div class="vs-dl"><p class="settings-note">Kokoro needs a one-time download of about ${k.size_mb[m]} MB from Hugging Face
        (checked against a fixed checksum; nothing about you is sent). Everything runs on this computer afterwards.</p>
        <div class="upd-actions"><button type="button" class="upd-btn primary" data-act="dl">Download Kokoro</button></div></div>`;
    }
    return "";
  }

  function paint() {
    const ready = draft.engine !== "kokoro" || st.kokoro.ready[draft.kokoro_model];
    box.innerHTML = `
      <div class="vs">
        <p class="vs-active">${esc(activeLine())}</p>
        <div class="vs-seg" role="tablist">${["piper", "kokoro"].map((e) =>
          `<button type="button" data-engine="${e}" class="${draft.engine === e ? "on" : ""}">${e === "piper" ? "Piper" : "Kokoro"}</button>`).join("")}</div>
        <p class="settings-note">${esc(spec("engine").help)}</p>
        ${voicePicker()}
        ${draft.engine === "kokoro" ? `<label class="vs-row"><span>Model size<small>${esc(spec("kokoro_model").help)}</small></span><select data-k="kokoro_model">${
          spec("kokoro_model").choices.map((c) => `<option value="${c}" ${c === draft.kokoro_model ? "selected" : ""}>${c}</option>`).join("")}</select></label>` : ""}
        ${downloadPanel()}
        <div class="vs-sliders">${specs().filter((s) => s.kind === "float").map(slider).join("")}</div>
        <p class="settings-note">These change how the voice sounds, not how it feels. Neither engine has emotion or style controls, so IO can't be made to sound happier or sadder.</p>
        <div class="vs-test">
          <div class="vs-presets">${PRESETS.map(([n], i) => `<button type="button" data-preset="${i}">${esc(n)}</button>`).join("")}</div>
          <textarea class="vs-text" rows="3" maxlength="700" spellcheck="false">${esc(text)}</textarea>
          <div class="upd-actions">
            <button type="button" class="upd-btn primary" data-act="play" ${busy || !ready ? "disabled" : ""}>${busy ? "Making it…" : "Play"}</button>
            <button type="button" class="upd-btn" data-act="save" ${!dirty() ? "disabled" : ""}>Save</button>
            <button type="button" class="upd-btn" data-act="reset">Reset to default</button>
          </div>
          <p class="settings-note ${note && note.bad ? "vs-bad" : ""}">${esc(note ? note.text : saved || (dirty() ? "Unsaved changes — Play to hear them, Save to use them." : ""))}</p>
        </div>
      </div>`;
    wire();
  }

  function wire() {
    box.querySelectorAll("[data-engine]").forEach((b) => { b.onclick = () => { draft.engine = b.dataset.engine; note = null; paint(); followDownload(); }; });
    box.querySelectorAll("select[data-k]").forEach((s) => { s.onchange = () => { draft[s.dataset.k] = s.value; note = null; paint(); followDownload(); }; });
    box.querySelectorAll("input[type=range]").forEach((r) => {
      r.oninput = () => {
        const sp = spec(r.dataset.k);
        draft[r.dataset.k] = Number(r.value);
        box.querySelector(`[data-o="${r.dataset.k}"]`).textContent = fmt(r.value) + sp.unit;
        saved = ""; note = null;
        box.querySelector('[data-act="save"]').disabled = !dirty();
      };
    });
    const ta = box.querySelector(".vs-text");
    ta.oninput = () => { text = ta.value; };
    box.querySelectorAll("[data-preset]").forEach((b) => { b.onclick = () => { text = PRESETS[b.dataset.preset][1]; ta.value = text; }; });
    const act = (n, fn) => { const b = box.querySelector(`[data-act="${n}"]`); if (b) b.onclick = fn; };
    act("play", play);
    act("save", save);
    act("reset", () => { draft = Object.fromEntries(st.specs.map((s) => [s.key, s.default])); saved = ""; note = null; paint(); });
    act("dl", () => ctx.api.kokoroDownload(draft.kokoro_model).then((k) => { st.kokoro = k; paint(); followDownload(); })
      .catch((e) => { note = { text: e.detail || String(e.message || e), bad: true }; paint(); }));
  }

  async function play() {
    stop(); busy = true; note = null; saved = ""; paint();
    try {
      const r = await ctx.api.voiceStudioPreview(box.querySelector(".vs-text").value, draft);
      const bytes = Uint8Array.from(atob(r.audio_b64), (c) => c.charCodeAt(0));
      const url = URL.createObjectURL(new Blob([bytes], { type: "audio/wav" }));
      audio = new Audio(url);
      audio.onended = () => URL.revokeObjectURL(url);
      audio.play().catch(() => {});
      note = { text: `${r.seconds}s of speech, made in ${r.synth_seconds}s.` };
    } catch (e) {
      note = { text: e.detail || String(e.message || e), bad: true };
      if (e.status === 409) followDownload();
    }
    busy = false; paint();
  }

  async function save() {
    try {
      const prev = st.kokoro;
      st = await ctx.api.voiceStudioSave(draft);
      draft = { ...st.settings }; note = null;
      saved = "Saved. IO speaks with this voice from now on.";
      st.kokoro = st.kokoro || prev;
    } catch (e) { note = { text: e.detail || String(e.message || e), bad: true }; }
    paint(); followDownload();
  }

  // While Kokoro downloads, follow it (progress, then ready or the error).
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
          `Downloading Kokoro… ${(st.kokoro.done / 1e6).toFixed(0)} of ${(st.kokoro.total / 1e6).toFixed(0)} MB`;
      } else paint();
      followDownload();
    }, 700);
  }

  box.innerHTML = '<p class="settings-note">Loading the voice studio…</p>';
  load();
  return () => { stop(); clearTimeout(poll); };
}
