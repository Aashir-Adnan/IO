// Voice input controller for the ask box. Deterministic: no model, no DOM
// beyond the `input` it is handed (value / placeholder / readOnly /
// dispatchEvent / focus), so it is testable in node with fakes.
//
//   const v = createVoiceInput({ input, createMic, submit, onState, silenceMs });
//   await v.start();   // live words stream INTO the input
//   await v.tick();    // call every frame while recording (level + silence)
//   await v.stop();    // keep the text in the box, wait for the user to send
//   await v.send();    // stop, then submit the box once
//   await v.cancel();  // stop, discard audio, restore what was in the box
//
// A stop (manual or silence) never sends, except a recording begun with
// start({ autoSend: true }) (the "Hey IO" flow): its silence stop sends. A second recording
// appends to whatever is in the box.

import { createDiag } from "./voicediag.js";

const HEARING_HOLD_MS = 400;
const SPEECH_LEVEL = 0.08;   // mic.level() above this counts as voice (0..1)

export function createVoiceInput({
  input, createMic, submit, onState = () => {},
  clock = () => performance.now(),
  silenceMs = 2500,          // quiet this long after speech → stop; 0 = off
  noSpeechMs = 8000,         // nothing said at all this long → stop + notice
  idlePlaceholder = null,
  autoSend: autoSendDefault = true,   // silence also sends; manual Stop never does
} = {}) {
  let mic = null, state = "idle", gen = 0, base = "", heard = false, autoSend = autoSendDefault, hearing = false;
  const diag = createDiag(clock);
  let hasAudio = false, lastSteps = "", starting = false;
  let t0 = 0, lastVoice = 0, lastText = "", ending = null, placeholder0 = "";

  const fire = (type) => { try { input.dispatchEvent(new Event(type, { bubbles: true })); } catch { /* ignore */ } };
  const put = (text) => { input.value = text; fire("input"); };
  const join = (a, b) => (a && b ? a.replace(/\s+$/, "") + " " + b : a || b);
  const emit = (extra = {}) => {
    const steps = diag.steps(state);
    lastSteps = JSON.stringify(steps);
    onState({ state, hearing, steps, hasAudio, ...extra });
  };

  async function start({ autoSend: auto = autoSendDefault } = {}) {
    if (state !== "idle" || starting) return false;      // a second tap while the mic is opening is ignored
    starting = true;
    autoSend = auto;
    const my = ++gen;
    base = input.value || "";
    diag.reset(); hasAudio = false;
    state = "starting"; emit(); state = "idle";       // the page reacts at once (the mic can take a moment to open)
    const m = createMic({
      onText: (t) => {
        if (my !== gen || state !== "recording") return;   // stragglers after stop/cancel
        diag.text(t);
        // words prove speech (a quiet mic), but they lag the voice: only the level extends the silence
        if (t && t !== lastText && !heard) { heard = true; lastVoice = clock(); }
        lastText = t || "";
        put(join(base, t || ""));
        if (JSON.stringify(diag.steps(state)) !== lastSteps) emit();    // transcript step turns green at once
      },
    });
    try { await m.start(); } catch { starting = false; emit({ error: true }); return false; }
    starting = false;
    mic = m;
    diag.reset();
    heard = hearing = false; lastText = ""; t0 = lastVoice = clock();
    state = "recording";
    placeholder0 = idlePlaceholder ?? input.placeholder;
    input.readOnly = true;
    if (!m.streaming) input.placeholder = "Listening…";
    emit();
    return true;
  }

  // Ends the recording and returns the transcript ("" if none). `discard`
  // throws the audio away instead of transcribing it.
  // after a failed utterance the strip keeps showing WHICH step failed
  function failedSteps(failure) {
    const s = diag.steps("idle");
    const bad = { no_audio: "mic", not_reaching: "mic", too_quiet: "speech", clipping: "speech", empty: "transcribing", failed: "transcribing" }[failure && failure.code];
    if (bad) s[bad] = "fail";
    if (bad === "transcribing") s.transcript = "fail";
    return { ...s, failure };
  }

  function finish(discard, notice) {
    if (ending) return ending;
    if (state !== "recording" || !mic) return Promise.resolve("");
    const m = mic; mic = null;
    state = "transcribing";
    hearing = false;
    diag.transcribing(true);
    gen++;                                   // ignore further interim callbacks
    emit();
    ending = (async () => {
      let transcript = "", error = null, stats = null;
      try { ({ transcript, error = null, stats = null } = (await m.stop()) || {}); } catch (e) { error = String((e && e.message) || e); }
      transcript = (transcript || "").trim();
      diag.transcribing(false);
      hasAudio = !!stats;
      const failure = discard ? null : diag.verdict({ transcript, error, stats });
      if (failure) notice = failure.text;
      input.readOnly = false;
      input.placeholder = placeholder0;
      if (discard) put(base);
      else if (transcript) put(join(base, transcript));
      else put(base);                        // nothing came back: drop the interim fragment
      state = "idle";
      ending = null;
      emit(!discard && !transcript && notice ? { notice, failure, steps: failedSteps(failure) } : {});
      if (!discard) { try { input.focus(); } catch { /* ignore */ } }
      return discard ? "" : transcript;
    })();
    return ending;
  }

  const stop = () => { autoSend = false; return finish(false); };   // the manual override: text waits
  const cancel = async () => { await finish(true); };
  let sending = false;
  async function send() {
    if (sending) return;                     // double tap / Enter + click
    sending = true;
    try {
      if (state === "recording" || ending) await finish(false);
      if (state !== "idle") return;
      const v = (input.value || "").trim();
      if (v) { submit(v); state = "sent"; emit(); state = "idle"; }
    } finally { sending = false; }
  }

  // Per-frame: silence detection from the existing level meter.
  async function tick() {
    if (state !== "recording" || !mic) return;
    const now = clock();
    if ((mic.level ? mic.level() : 0) > SPEECH_LEVEL) { heard = true; lastVoice = now; }
    const h = heard && now - lastVoice < HEARING_HOLD_MS;           // "hearing you" for a beat after each sound
    diag.sample(mic.level ? mic.level() : 0);
    if (mic.received) diag.server(mic.received());
    const stepsNow = JSON.stringify(diag.steps(state));
    if (h !== hearing) { hearing = h; emit(); }
    else if (stepsNow !== lastSteps) emit();
    if (heard) {
      if (silenceMs > 0 && now - lastVoice >= silenceMs) {
        const t = await finish(false, "Didn't catch that.");
        if (autoSend && t) await send();
      }
    } else if (noSpeechMs > 0 && now - t0 >= noSpeechMs) {
      await finish(false, "Didn't catch anything."); autoSend = false;
    }
  }

  return {
    start, stop, send, cancel, tick,
    get state() { return state; },
    get recording() { return state === "recording"; },
    level: () => (mic && mic.level ? mic.level() : 0),
    get elapsedMs() { return clock() - t0; },
    get hasAudio() { return hasAudio; },
  };
}
