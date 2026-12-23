import { BlackHole } from "../components/blackhole.js";
import { personaState, voiceLevel } from "../motion.js";
import { icon } from "../vendor/icons.js";
import { createMic } from "../mic.js";
import { createVoiceInput } from "../voiceinput.js";
import { mountBoard } from "../widgets/board.js";
import { mountAttach } from "../attach.js";

function greet(clockIso) {
  const h = clockIso ? new Date(clockIso).getHours() : new Date().getHours();
  return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}
const pad = (n) => String(n).padStart(2, "0");
const weekday = (d) => d.toLocaleDateString([], { weekday: "long" }).toUpperCase();
const monthDay = (d) => d.toLocaleDateString([], { month: "long", day: "numeric" }).toUpperCase();
const mmss = (secs) => `${Math.floor(secs / 60)}:${pad(secs % 60)}`;

// Rotating placeholder — one example per feature so the ask bar reads as a
// chatbot prompt, not a search box.
const EXAMPLES = [
  "What are my tasks today?",
  "Open the folder called Downloads",
  "When did I last see Marcus?",
  "Whose birthday is coming up?",
  "What does my lease say about pets?",
  "I had coffee with Sana this morning",
  "Guess who I ran into at work",
  "How's my gym been going?",
  "Find the Granjur invoice",
];

export function mount(root, ctx) {
  root.innerHTML = `
    <section class="standby">
      <div class="standby-stage">
        <div class="standby-orb"></div>
        <div class="standby-clock">
          <div class="standby-clockrow">
            <div class="standby-time">
              <span class="clk-h"></span>
              <span class="clk-m"></span>
            </div>
            <div class="clk-when">
              <span class="clk-day"></span>
              <span class="clk-date"></span>
            </div>
          </div>
          <div class="hair"></div>
          <div class="standby-agenda"></div>
        </div>
      </div>
      <div class="standby-widgets"></div>
      <div class="standby-foot">
        <div class="standby-greet"></div>
        <form class="askbar">
          <button type="button" class="askbar-mic" aria-label="Voice input" title="Voice input">${icon("mic", { size: 18 })}</button>
          <textarea class="askbar-in" rows="1" placeholder="Ask IO anything" autocomplete="off"></textarea>
          <button type="button" class="askbar-act" data-act="widgets" aria-label="Edit widgets" title="Edit widgets">${icon("squaresFour", { size: 17 })}</button>
          <button type="button" class="askbar-cancel" aria-label="Cancel recording" title="Cancel — discard this recording">${icon("x", { size: 16 })}</button>
          <button type="submit" class="askbar-send" aria-label="Send">${icon("arrowUp", { size: 17 })}</button>
          <div class="askbar-live">
            <span class="askbar-bars" aria-hidden="true">${"<i></i>".repeat(6)}</span>
            <span class="askbar-state" role="status" aria-live="polite" data-s="listening">Listening…</span>
            <span class="askbar-elapsed lbl" aria-hidden="true">0:00</span>
          </div>
        </form>
      </div>
    </section>`;

  // Nexus, the persona: centre stage on the pitch-black home.
  // transparent: no dark rectangle — the disk adds light over the page and
  // the event horizon (blackhole.js) is the only opaque part
  const orb = BlackHole(root.querySelector(".standby-orb"),
    { variant: "nexus", mode: "standby", fill: true, transparent: true });
  personaState("standby");

  const hEl = root.querySelector(".clk-h");
  const mEl = root.querySelector(".clk-m");
  const dayEl = root.querySelector(".clk-day");
  const dateEl = root.querySelector(".clk-date");
  const tick = () => {
    const now = new Date();
    hEl.textContent = pad(now.getHours());
    mEl.textContent = pad(now.getMinutes());
    dayEl.textContent = weekday(now);
    dateEl.textContent = monthDay(now);
  };
  tick();
  const timer = setInterval(tick, 10000);

  const form = root.querySelector(".askbar");
  const input = root.querySelector(".askbar-in");
  const elapsedEl = root.querySelector(".askbar-elapsed");

  const grow = () => {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 132) + "px";
  };
  input.addEventListener("input", grow);
  grow();

  const attach = mountAttach(form, ctx);   // the + menu and its chips (never auto-sent)
  const submit = async (text) => {
    const v = (text ?? input.value).trim();
    if (!v) return;
    const full = await attach.commit(v);   // register chips via the library flow; null = one was refused
    if (full === null) return;
    attach.done();
    input.value = "";
    grow();
    freezePlaceholder();
    form.classList.add("busy");
    input.setAttribute("placeholder", "Working…");
    ctx._pending = full;         // conversation.js sends it once it's mounted
    ctx.goto("conversation");
  };
  form.addEventListener("submit", (e) => { e.preventDefault(); voice.send(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); voice.send(); }
  });

  // widget board: premade widgets; the ask-bar button toggles edit mode
  const boardHost = root.querySelector(".standby-widgets");
  const board = mountBoard(boardHost, ctx);
  const widgetsBtn = root.querySelector('[data-act="widgets"]');
  widgetsBtn.addEventListener("click", () => board.toggleEdit());
  boardHost.addEventListener("wb-edit", (e) => widgetsBtn.classList.toggle("on", e.detail));

  // ── rotating placeholder ──────────────────────────────────────────────
  const shuffled = EXAMPLES.slice().sort(() => Math.random() - 0.5);
  let exIdx = 0, exFrozen = false, phTimer = null, phSwap = null;
  const cyclePlaceholder = () => {
    if (exFrozen) return;
    input.classList.add("ph-fade");
    phSwap = setTimeout(() => {
      input.setAttribute("placeholder", shuffled[exIdx++ % shuffled.length]);
      input.classList.remove("ph-fade");
    }, 200);
  };
  const freezePlaceholder = () => {
    if (exFrozen) return;
    exFrozen = true;
    clearInterval(phTimer); clearTimeout(phSwap);
    input.classList.remove("ph-fade");
  };
  // keep cycling while the field is focused-but-empty; stop once they type
  input.addEventListener("input", () => { if (input.value) freezePlaceholder(); });
  const phFirst = setTimeout(cyclePlaceholder, 1600);
  phTimer = setInterval(cyclePlaceholder, 4500);

  // ── voice: live words stream into the ask box; Stop keeps them, Send sends ──
  // (voiceinput.js holds the logic and is unit-tested; this wires it to the DOM)
  let raf = null, recT0 = 0;
  const micBtn = root.querySelector(".askbar-mic");
  const cancelBtn = root.querySelector(".askbar-cancel");
  const micIcon = micBtn.innerHTML;
  const stopIcon = icon("stop", { size: 16 });
  let noticeT = null;
  // "Hey IO": a wake word starts a recording that sends itself after the silence stop (wake.js)
  const wk = ctx.wake.wireStandby({ start: () => voice.start({ autoSend: true }) });

  const loop = async () => {
    if (!voice.recording) { raf = null; return; }
    const lv = voice.level();
    orb.setLevel(0.2 + lv * 0.8);
    voiceLevel(lv);                      // the status word's weight follows the voice
    elapsedEl.textContent = mmss(Math.floor(voice.elapsedMs / 1000));
    await voice.tick();                  // silence auto-stop (deterministic, level-based)
    raf = voice.recording ? requestAnimationFrame(loop) : null;
  };

  const stateEl = root.querySelector(".askbar-state");
  const STATE_LABEL = { listening: "Listening…", hearing: "Hearing you", processing: "Processing…", sent: "Sent" };
  const setStateLabel = (k) => { stateEl.dataset.s = k; stateEl.textContent = STATE_LABEL[k]; };

  const onVoiceState = ({ state, hearing, notice, error }) => {
    if (state === "recording") setStateLabel(hearing ? "hearing" : "listening");
    else if (state === "transcribing") setStateLabel("processing");
    else if (state === "sent") { setStateLabel("sent"); form.classList.add("sent"); }
    const rec = state === "recording", busy = state === "transcribing";
    form.classList.toggle("recording", rec);
    form.classList.toggle("transcribing", busy);
    form.classList.toggle("sent", state === "sent");
    micBtn.disabled = busy;
    micBtn.innerHTML = rec ? stopIcon : micIcon;
    micBtn.setAttribute("aria-label", rec ? "Stop recording" : "Voice input");
    micBtn.title = rec ? "Stop — keep the text so you can edit it, then press Send" : "Voice input";
    if (rec) {
      freezePlaceholder();
      orb.setMode("listening"); personaState("listening");
      recT0 = performance.now();
      if (!raf) raf = requestAnimationFrame(loop);
    } else if (busy) {
      orb.setMode("thinking"); personaState("thinking");
    } else {
      if (raf) { cancelAnimationFrame(raf); raf = null; }
      elapsedEl.textContent = "0:00";
      orb.setMode("standby"); personaState("standby"); orb.setLevel(0.32);
    }
    if (notice || error) wk.ended();
    if (notice) {
      input.placeholder = notice;
      clearTimeout(noticeT);
      noticeT = setTimeout(() => { if (!input.value) input.placeholder = "Ask IO anything"; }, 3500);
    }
    if (error) { input.placeholder = "Couldn't reach the microphone."; }
    grow();
  };

  const voice = createVoiceInput({
    input,
    idlePlaceholder: "Ask IO anything",
    createMic: ({ onText }) => createMic(ctx, { onText, preroll: wk.takePreroll() }),
    submit: (t) => { wk.voiceSubmit(); submit(t); },
    onState: onVoiceState,
    silenceMs: Math.round((ctx.store.get().silenceStopS ?? 1.2) * 1000),
    autoSend: ctx.store.get().autoSend !== false,
  });

  micBtn.addEventListener("click", () => {
    if (voice.recording) { voice.stop(); return; }
    if (voice.state !== "idle") return;
    if (!ctx.store.get().voiceOk) { ctx.openSettings(); return; }
    voice.start();
  });
  cancelBtn.addEventListener("click", () => { wk.ended(); voice.cancel(); });

  // ── data ──────────────────────────────────────────────────────────────
  let data = { greeting_name: "there", stats: {}, chips: [] };
  ctx.api.standby().then((d) => {
    data = d;
    root.querySelector(".standby-greet").textContent =
      `${greet(data.stats && data.stats.clock)}, ${data.greeting_name}.`;
    const agenda = root.querySelector(".standby-agenda");
    const chips = data.chips || [];
    agenda.innerHTML = chips.map((c, i) =>
      `<button class="agenda-row${i === chips.length - 1 ? " dim" : ""}" type="button">
         <span class="agenda-when">${icon(
           c.icon === "list-checks" ? "listChecks" : c.icon === "users-three" ? "usersThree" : "circle",
           { size: 12 },
         )}</span>
         <span class="agenda-text">${c.text}</span>
       </button>`).join("");
    agenda.onclick = (e) => {
      const b = e.target.closest(".agenda-row");
      if (b) submit(b.querySelector(".agenda-text").textContent.trim());
    };
  }).catch(() => { /* offline */ });

  const onKey = (e) => {
    if (e.code === "Space" && e.altKey && ctx.store.get().voiceOk) {
      e.preventDefault();
      micBtn.click();
    }
  };
  document.addEventListener("keydown", onKey);
  setTimeout(() => input.focus(), 30);

  root._cleanup = () => {
    clearInterval(timer);
    clearInterval(phTimer); clearTimeout(phSwap); clearTimeout(phFirst);
    document.removeEventListener("keydown", onKey);
    attach.destroy();
    wk.destroy();
    if (raf) cancelAnimationFrame(raf);
    clearTimeout(noticeT);
    if (voice.recording) { voice.cancel(); }
    board.destroy();
    orb.destroy();
  };
}
