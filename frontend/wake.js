// "Hey IO" — the page side of the wake word. The listening itself runs in the
// IO service (a small local detector; see io_assistant/wake/). This file:
//   · keeps /ws/wake open, paints the topbar indicator (the one-click off switch)
//   · tells the service when the page is recording / speaking so IO never
//     wakes itself (holds: "mic", "tts", "call")
//   · on a wake: raises the window, goes home and opens the mic; the spoken
//     command auto-sends when you stop talking (silence_ms, default 2.5 s)
//   · speaks the reply, and listens again (no wake word) when IO asked a
//     numbered "which one?" question
//   · the one-time first-run explanation and the Settings section
// Nothing here records or stores audio.

import { icon } from "./vendor/icons.js";
import { createMic } from "./mic.js";
import { sendTurn } from "./views/conversation.js";

const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const mb = (b) => Math.max(1, Math.round((b || 0) / 1e6));

// ── silence auto-stop (shared by wake commands and the follow-up question) ──
// Calls onSilence() once the voice has been quiet for `silenceMs` after speech,
// onGiveUp() if nobody says anything for `graceMs`. touch() = new transcript text.
export function autoStopOnSilence(level, { silenceMs = 2500, graceMs = 8000, maxMs = 60000, onSilence, onGiveUp }) {
  const t0 = performance.now();
  let last = t0, heard = false, done = false;
  const tick = () => {
    if (done) return;
    const now = performance.now();
    if (level() > 0.06) { heard = true; last = now; }
    if (heard && now - last > silenceMs) { done = true; clearInterval(iv); onSilence(); }
    else if (!heard && now - t0 > graceMs) { done = true; clearInterval(iv); onGiveUp && onGiveUp(); }
    else if (now - t0 > maxMs) { done = true; clearInterval(iv); onSilence(); }
  };
  const iv = setInterval(tick, 100);
  return {
    touch() { heard = true; last = performance.now(); },
    cancel() { done = true; clearInterval(iv); },
  };
}

export function createWake(ctx) {
  let ws = null, retry = 0, state = { state: "off" };
  const holds = new Map();               // reason -> count
  let introShown = false, followUp = null;
  const chip = document.getElementById("wake-chip");

  // ── connection ────────────────────────────────────────────────────────
  function connect() {
    try {
      ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/wake`);
    } catch { return; }
    ws.onopen = () => { retry = 0; for (const r of holds.keys()) send({ type: "hold", reason: r }); };
    ws.onmessage = (e) => {
      let m; try { m = JSON.parse(e.data); } catch { return; }
      if (m.type === "state") { state = m; ctx.store.set({ wake: m }); paint(); maybeIntro(); }
      else if (m.type === "wake") onWake();
    };
    ws.onclose = () => { ws = null; setTimeout(connect, Math.min(15000, 1000 * 2 ** retry++)); };
    ws.onerror = () => { try { ws.close(); } catch { /* ignore */ } };
  }
  const send = (o) => { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); };

  // ── holds: the page tells the service when it is using audio ──────────
  // a page that forgets to release (a stuck audio context, a crashed flow) must
  // not leave the detector off for good: every hold expires on its own
  const MAX_MS = { tts: 90000, mic: 300000, call: 3600000 };
  const timers = new Map();
  function hold(reason) {
    const n = (holds.get(reason) || 0) + 1;
    holds.set(reason, n);
    if (n === 1) send({ type: "hold", reason });
    clearTimeout(timers.get(reason));
    timers.set(reason, setTimeout(() => { holds.delete(reason); send({ type: "release", reason }); }, MAX_MS[reason] || 120000));
  }
  function release(reason) {
    const n = (holds.get(reason) || 0) - 1;
    if (n > 0) { holds.set(reason, n); return; }
    if (!holds.has(reason)) return;
    holds.delete(reason);
    clearTimeout(timers.get(reason)); timers.delete(reason);
    send({ type: "release", reason });
  }
  // IO's own voice: every speech.play holds "tts" until it ends or is stopped
  function attachSpeech(speech) {
    const play = speech.play;
    speech.play = async (...a) => {
      hold("tts");
      try { return await play(...a); } finally { release("tts"); }
    };
  }
  // the voice-call view records through its own recorder
  let inCall = false;
  ctx.store.subscribe((s) => {
    const call = s.view === "talk";
    if (call !== inCall) { inCall = call; call ? hold("call") : release("call"); }
  });

  // ── indicator + switch ────────────────────────────────────────────────
  const LABEL = {
    listening: ["Hey IO", "Listening for “Hey IO” on this computer. Click to turn off."],
    paused: ["Hey IO", "Paused while IO is using the microphone or speaking."],
    off: ["Hey IO off", "Hey IO is off. Click to turn it on."],
    needs_download: ["Set up Hey IO", "Hey IO needs a one-time download. Click to set it up."],
    unavailable: ["Hey IO off", ""],
  };
  function paint() {
    if (!chip) return;
    const st = state.state || "off";
    let [text, title] = LABEL[st] || LABEL.off;
    if (st === "downloading") {
      const d = state.download || {};
      text = d.total ? `Hey IO ${Math.round(100 * d.done / d.total)}%` : "Hey IO…";
      title = "Downloading Hey IO’s speech check…";
    }
    if (st === "unavailable") title = `${state.reason || "No microphone"} — Hey IO stays off.`;
    chip.hidden = false;
    chip.dataset.state = st;
    chip.title = title;
    chip.setAttribute("aria-label", title);
    chip.innerHTML = `<i class="wake-dot"></i><span>${esc(text)}</span>`;
  }
  async function put(enabled) {
    try {
      const r = await fetch("/wake", { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ enabled }) });
      if (r.ok) { state = await r.json(); ctx.store.set({ wake: state }); paint(); }
    } catch { /* offline */ }
  }
  const post = (p) => fetch(p, { method: "POST" }).then((r) => r.json()).catch(() => null);
  function chipClick() {
    const st = state.state;
    if (st === "needs_download") showIntro();
    else if (st === "off" || st === "unavailable") put(true);
    else if (st === "listening" || st === "paused") put(false);
  }
  if (chip) chip.onclick = chipClick;

  // ── first-run explanation (once) ──────────────────────────────────────
  function maybeIntro() {
    if (introShown || state.intro_seen !== false || state.state === "off" && state.enabled === false) return;
    if (document.querySelector(".tour")) { setTimeout(maybeIntro, 4000); return; }
    introShown = true;
    setTimeout(showIntro, 1200);
  }
  function showIntro() {
    if (document.querySelector(".wake-intro")) return;
    const need = state.state === "needs_download";
    const el = document.createElement("div");
    el.className = "wake-intro";
    el.innerHTML = `
      <div class="wake-card" role="dialog" aria-labelledby="wake-t">
        <h3 id="wake-t">${icon("mic", { size: 16 })} Say “Hey IO”</h3>
        <p>While IO is open, a small program on this computer listens for the words “Hey IO”, so you can talk to IO without touching anything: “Hey IO, pull up my work folder.”</p>
        <p class="wake-fine">Nothing is recorded or saved, and no audio ever leaves this computer. You’ll see “Hey IO” at the top whenever it’s listening; click it, or use Settings, to turn it off. It stops when you close IO.${
          need ? ` It needs a one-time ${mb(state.download && state.download.bytes)} MB download (huggingface.co) for a short speech check.` : ""}</p>
        <div class="wake-actions">
          <button type="button" class="upd-btn primary" data-keep>${need ? "Download and keep on" : "Keep on"}</button>
          <button type="button" class="upd-btn" data-off>Turn off</button>
        </div>
      </div>`;
    document.body.appendChild(el);
    const done = () => el.remove();
    el.querySelector("[data-keep]").onclick = async () => { done(); await post("/wake/intro-seen"); if (need) await post("/wake/download"); };
    el.querySelector("[data-off]").onclick = async () => { done(); await put(false); await post("/wake/intro-seen"); };
  }

  // ── a wake: go home, listen, auto-send ────────────────────────────────
  function onWake() {
    if (followUp) return;
    fetch("/window/raise", { method: "POST" }).catch(() => {});
    ctx._wakeNext = true;
    if (ctx.store.get().view !== "standby") ctx.goto("standby");
    else window.dispatchEvent(new CustomEvent("io:wake"));
  }
  // the service hands over the audio since the wake phrase and lets go of the mic
  async function takeover() {
    try {
      const r = await fetch("/wake/takeover", { method: "POST" });
      const b = await r.arrayBuffer();
      return b.byteLength >= 2 ? new Int16Array(b.slice(0, b.byteLength - (b.byteLength % 2))) : null;
    } catch { return null; }
  }
  // standby calls this once; returns the hooks it needs (see views/standby.js)
  function wireStandby({ start, stop, level }) {
    let armed = false, guard = null, up = false, pre = null, lastText = null;
    const begin = async () => {
      if (!ctx.store.get().voiceOk) return;
      armed = true; up = false; lastText = null;
      pre = await takeover();               // what was said right after "Hey IO"
      let r;
      try { r = await start(); } catch { r = false; }
      if (r === false || !up) armed = false;       // already recording, or the mic failed
    };
    const listener = () => { if (ctx._wakeNext) { ctx._wakeNext = false; begin(); } };
    window.addEventListener("io:wake", listener);
    if (ctx._wakeNext) { ctx._wakeNext = false; setTimeout(begin, 250); }
    return {
      started() {                 // the mic is open
        up = true;
        if (!armed) return;
        const silenceMs = state.silence_ms || 2500;
        guard = autoStopOnSilence(level, {
          silenceMs, onSilence: () => stop(), onGiveUp: () => { armed = false; stop(); },
        });
      },
      takePreroll() { const p = pre; pre = null; return p; },
      touch(text) { if (guard && text !== lastText) { lastText = text; guard.touch(); } },
      ended() { if (guard) guard.cancel(); guard = null; },
      voiceSubmit() { ctx._voiceTurn = armed; armed = false; },
      destroy() { window.removeEventListener("io:wake", listener); if (guard) guard.cancel(); },
    };
  }

  // ── replies to a spoken command ───────────────────────────────────────
  // called by app.js for every reply; only acts on turns that began by voice
  async function onReply(frame) {
    if (!ctx._voiceTurn) return;
    ctx._voiceTurn = false;
    const text = frame && frame.text;
    if (text && ctx.store.get().autoSpeak !== "never") {
      const say = ctx.speech.play("/voice/speak", { text: text.replace(/^\s*\d+\.\s.*$/gm, "").trim() || text }).catch(() => {});
      await Promise.race([say, new Promise((r) => setTimeout(r, 25000))]);   // never wait on a stuck player
    }
    if (frame && frame.pending_token && frame.gate_kind === "folder_choice") listenForAnswer(frame.pending_token);
  }

  // "which one?" → listen again, no wake word, and send the answer with the token
  async function listenForAnswer(token) {
    if (followUp || !ctx.store.get().voiceOk) return;
    const pill = document.createElement("div");
    pill.className = "wake-pill";
    pill.innerHTML = `<i class="wake-dot"></i><span>Listening… say the number</span><button type="button" aria-label="Cancel">Cancel</button>`;
    document.body.appendChild(pill);
    let lastT = null;      // only new words count as speech (the service repeats partials)
    const mic = createMic(ctx, { onText: (t) => { if (t !== lastT) { lastT = t; followUp && followUp.guard && followUp.guard.touch(); } } });   // no wake word here: nothing to hand over
    const end = () => { pill.remove(); followUp = null; };
    try { await mic.start(); } catch { end(); return; }
    followUp = { guard: null };
    let finished = false;
    const finish = async (send) => {
      if (finished) return;
      finished = true;
      if (followUp && followUp.guard) followUp.guard.cancel();
      let transcript = "";
      try { ({ transcript } = await mic.stop()); } catch { /* ignore */ }
      end();
      if (send && transcript && transcript.trim()) { ctx._voiceTurn = true; sendTurn(ctx, transcript.trim(), { confirmToken: token }); }
    };
    followUp.guard = autoStopOnSilence(() => mic.level(), {
      silenceMs: state.silence_ms || 2500, graceMs: 10000,
      onSilence: () => finish(true), onGiveUp: () => finish(false),
    });
    pill.querySelector("button").onclick = () => finish(false);
  }

  connect();
  paint();
  return { hold, release, attachSpeech, wireStandby, onReply, state: () => state, put, post };
}

// ── Settings → Hey IO ────────────────────────────────────────────────────
export function mountWakeSettings(host, ctx) {
  const w = ctx.wake;
  const draw = () => {
    const s = (w && w.state()) || { state: "off" };
    const on = s.state !== "off" && s.state !== "unavailable";
    const line = {
      listening: "Listening for “Hey IO” right now.",
      paused: "Paused while IO is using the microphone or speaking.",
      needs_download: `Needs a one-time ${mb(s.download && s.download.bytes)} MB download (huggingface.co).`,
      downloading: "Downloading…",
      unavailable: `${s.reason || "No microphone"}. It stays off.`,
      off: "Off. IO isn’t listening.",
    }[s.state] || "";
    host.innerHTML = `
      <label class="settings-row"><span>Listen for “Hey IO”</span>
        <input type="checkbox" id="set-wake" ${on || s.enabled ? "checked" : ""} /></label>
      <p class="settings-note">${esc(line)} Runs only while IO is open, entirely on this computer; nothing is recorded or sent anywhere.</p>
      ${s.state === "needs_download" ? `<div class="upd-actions"><button type="button" class="upd-btn primary" data-dl>Download</button></div>` : ""}`;
    host.querySelector("#set-wake").onchange = (e) => w && w.put(e.target.checked);
    const dl = host.querySelector("[data-dl]");
    if (dl) dl.onclick = () => w && w.post("/wake/download");
  };
  draw();
  return ctx.store.subscribe((st) => { if (st.wake && host.isConnected) draw(); });
}
