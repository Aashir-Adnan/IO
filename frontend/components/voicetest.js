// Settings → Voice: the noise-suppression switch and "Test my mic" (record 5 s, see
// the level live, then hear exactly what IO would hear — raw and after suppression).
// The recording goes only to IO's own service, is kept in memory for a few minutes
// and then forgotten (voice diagnostics: GET /voice/last/*); nothing is stored or sent elsewhere.
import { WavRecorder } from "../vendor/recorder.js";
import { playLast, paintBars, stopPlayback } from "../voiceui.js";

const esc = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const SECONDS = 5;

export function mountVoiceTest(box, ctx) {
  let denoise = true, state = "idle", result = null, err = null, left = SECONDS;
  const hist = [];

  const verdictText = (r) => {
    if (r.raw.verdict !== "ok") return r.raw.message;
    if (r.heard.verdict !== "ok") return "Your microphone is fine, but noise suppression made the audio too quiet. Try turning it off.";
    return `All good: IO heard you clearly.${r.raw.speech_ratio < 0.15 ? " (Very little of it sounded like speech — say a sentence.)" : ""}`;
  };

  function paint() {
    box.innerHTML = `
      <label class="settings-row"><span>Noise suppression</span>
        <input type="checkbox" id="set-denoise" ${denoise ? "checked" : ""} /></label>
      <p class="settings-note">Cleans steady background noise (fans, hum, hiss) before IO transcribes. Switch it off to see whether it is hurting recognition.</p>
      <div class="vt">
        <div class="upd-actions"><button type="button" class="upd-btn primary" data-test ${state === "idle" ? "" : "disabled"}>${
          state === "recording" ? `Recording… ${left}s` : state === "checking" ? "Checking…" : "Test my mic"}</button></div>
        <span class="askbar-bars vt-bars" aria-hidden="true" ${state === "recording" ? "" : "hidden"}>${"<i></i>".repeat(24)}</span>
        ${err ? `<p class="settings-note vs-bad">${esc(err)}</p>` : ""}
        ${result ? `<p class="settings-note" role="status">${esc(verdictText(result))}</p>
          <div class="upd-actions">
            <button type="button" class="upd-btn" data-play="heard">Play what IO heard</button>
            <button type="button" class="upd-btn" data-play="raw">Play raw mic</button>
          </div>
          <p class="settings-note">Kept in memory on this computer for a few minutes, then forgotten. Never saved or sent anywhere.</p>` : ""}
      </div>`;
    box.querySelector("#set-denoise").onchange = async (e) => {
      const want = e.target.checked;
      try {
        const r = await fetch("/voice/input", { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ denoise: want }) });
        denoise = r.ok ? (await r.json()).denoise : !want;
      } catch { denoise = !want; }
      paint();
    };
    const t = box.querySelector("[data-test]");
    if (t) t.onclick = run;
    box.querySelectorAll("[data-play]").forEach((b) => { b.onclick = () => playLast(b.dataset.play).catch(() => { err = "That recording is gone. Test again."; result = null; paint(); }); });
  }

  async function run() {
    stopPlayback(); err = null; result = null; hist.length = 0; left = SECONDS;
    const rec = new WavRecorder();
    try { await rec.start(); } catch { err = "Couldn't open the microphone. Check that IO is allowed to use it."; paint(); return; }
    state = "recording"; paint();
    const bars = () => [...box.querySelectorAll(".vt-bars i")];
    const t0 = performance.now();
    await new Promise((done) => {
      const tick = () => {
        const el = (performance.now() - t0) / 1000;
        hist.push(rec.level()); if (hist.length > 24) hist.shift();
        paintBars(bars(), hist);
        const l = Math.max(0, Math.ceil(SECONDS - el));
        if (l !== left) { left = l; const b = box.querySelector("[data-test]"); if (b) b.textContent = `Recording… ${left}s`; }
        el >= SECONDS ? done() : requestAnimationFrame(tick);
      };
      tick();
    });
    state = "checking"; paint();
    try {
      const blob = await rec.stop();
      const r = await fetch("/voice/mictest", { method: "POST", body: blob });
      if (!r.ok) throw new Error("The check failed.");
      result = await r.json();
    } catch (e) { err = String((e && e.message) || e); }
    state = "idle"; paint();
  }

  fetch("/voice/input").then((r) => r.json()).then((j) => { denoise = !!j.denoise; paint(); }).catch(paint);
  paint();
  return () => stopPlayback();
}
