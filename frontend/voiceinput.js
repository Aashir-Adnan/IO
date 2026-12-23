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

const SPEECH_LEVEL = 0.08;   // mic.level() above this counts as voice (0..1)

export function createVoiceInput({
  input, createMic, submit, onState = () => {},
  clock = () => performance.now(),
  silenceMs = 2500,          // quiet this long after speech → stop; 0 = off
  noSpeechMs = 8000,         // nothing said at all this long → stop + notice
  idlePlaceholder = null,
} = {}) {
  let mic = null, state = "idle", gen = 0, base = "", heard = false, autoSend = false;
  let t0 = 0, lastVoice = 0, ending = null, placeholder0 = "";

  const fire = (type) => { try { input.dispatchEvent(new Event(type, { bubbles: true })); } catch { /* ignore */ } };
  const put = (text) => { input.value = text; fire("input"); };
  const join = (a, b) => (a && b ? a.replace(/\s+$/, "") + " " + b : a || b);
  const emit = (extra = {}) => onState({ state, ...extra });

  async function start({ autoSend: auto = false } = {}) {
    if (state !== "idle") return false;
    autoSend = auto;
    const my = ++gen;
    base = input.value || "";
    const m = createMic({
      onText: (t) => {
        if (my !== gen || state !== "recording") return;   // stragglers after stop/cancel
        if (t) { heard = true; lastVoice = clock(); }
        put(join(base, t || ""));
      },
    });
    try { await m.start(); } catch { emit({ error: true }); return false; }
    mic = m;
    heard = false; t0 = lastVoice = clock();
    state = "recording";
    placeholder0 = idlePlaceholder ?? input.placeholder;
    input.readOnly = true;
    if (!m.streaming) input.placeholder = "Listening…";
    emit();
    return true;
  }

  // Ends the recording and returns the transcript ("" if none). `discard`
  // throws the audio away instead of transcribing it.
  function finish(discard, notice) {
    if (ending) return ending;
    if (state !== "recording" || !mic) return Promise.resolve("");
    const m = mic; mic = null;
    state = "transcribing";
    gen++;                                   // ignore further interim callbacks
    emit();
    ending = (async () => {
      let transcript = "";
      try { ({ transcript } = (await m.stop()) || {}); } catch { /* ignore */ }
      transcript = (transcript || "").trim();
      input.readOnly = false;
      input.placeholder = placeholder0;
      if (discard) put(base);
      else if (transcript) put(join(base, transcript));
      else put(base);                        // nothing came back: drop the interim fragment
      state = "idle";
      ending = null;
      emit(!discard && !transcript && notice ? { notice } : {});
      if (!discard) { try { input.focus(); } catch { /* ignore */ } }
      return discard ? "" : transcript;
    })();
    return ending;
  }

  const stop = () => finish(false);
  const cancel = async () => { await finish(true); };
  let sending = false;
  async function send() {
    if (sending) return;                     // double tap / Enter + click
    sending = true;
    try {
      if (state === "recording" || ending) await finish(false);
      if (state !== "idle") return;
      const v = (input.value || "").trim();
      if (v) submit(v);
    } finally { sending = false; }
  }

  // Per-frame: silence detection from the existing level meter.
  async function tick() {
    if (state !== "recording" || !mic) return;
    const now = clock();
    if ((mic.level ? mic.level() : 0) > SPEECH_LEVEL) { heard = true; lastVoice = now; }
    if (heard) {
      if (silenceMs > 0 && now - lastVoice >= silenceMs) { await finish(false); if (autoSend) await send(); }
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
  };
}
