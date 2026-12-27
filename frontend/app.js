import { syncMessage } from "./sync.js";
import { createStore } from "./state.js";
import { Api } from "./api.js";
import { icon } from "./vendor/icons.js";
import { mount as mountStandby } from "./views/standby.js";
import { mount as mountListening } from "./views/listening.js";
import { mount as mountConversation } from "./views/conversation.js";
import { mount as mountLibrary } from "./views/library.js";
import { mount as mountRecords } from "./views/records.js";
import { mount as mountTasks } from "./views/tasks.js";
import { mount as mountGalaxy } from "./views/galaxy.js";
import { looksLikeExport } from "./imports.js";
import { Settings } from "./components/settings.js";
import { createSpeechPlayer } from "./speech.js";
import { createTurns } from "./turns.js";
import { leaveView, enterView } from "./motion.js";
import { createNav, HOME } from "./nav.js";
import { paintNav } from "./navbar.js";
import { mountSidebar } from "./sidebar.js";
import { startTour, shouldStart } from "./tour.js";
import { createWake } from "./wake.js";
import { shouldSpeakTyped, speakHint } from "./speak.js";

const VIEWS = {
  standby: mountStandby,
  talk: mountListening,
  conversation: mountConversation,
  library: mountLibrary,
  records: mountRecords,
  tasks: mountTasks,
  galaxy: mountGalaxy,
  // legacy aliases — the library view covers both
  gallery: mountLibrary,
  files: mountLibrary,
};

const store = createStore({
  view: "standby",
  conversationId: null,
  conversationTitle: null,
  transcript: [],
  busy: false,
  autoSpeak: "always",
  voiceOk: false,
  voiceReason: null,
  sttStreaming: false,
  silenceStopS: 1.2,
  autoSend: true,
  sttProvider: "whisper",
  connection: "connecting",
  typingCps: 45,
  minThinkMs: 600,
  gallery: null,
});

const nav = createNav(store.get().view);
const api = Api("");
let ws;
let currentAudio = null;
let audioHeld = false;
let settings;
function releaseAudio() { if (audioHeld && ctx.wake) { audioHeld = false; ctx.wake.release("tts"); } }
const speech = createSpeechPlayer();

function speak(audioB64) {
  if (!audioB64 || store.get().autoSpeak === "never") return;
  stopAudio();
  const bytes = Uint8Array.from(atob(audioB64), (c) => c.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: "audio/wav" }));
  currentAudio = new Audio(url);
  currentAudio.play().catch(() => {});
  if (ctx.wake) { ctx.wake.hold("tts"); audioHeld = true; }     // "Hey IO" ignores IO's own voice
  currentAudio.onended = () => { URL.revokeObjectURL(url); currentAudio = null; releaseAudio(); };
}
// A reply spoken sentence by sentence: playback starts after the first one.
// Before the one-time voice download the server says 409 and IO simply stays
// silent; Settings → Voice shows the download.
function speakStream(text) {
  if (!text || store.get().autoSpeak === "never") return;
  speech.play("/voice/speak", { text }).catch(speakFailed);
}
// Never silent: a missing voice or a failed stream shows one small hint per session.
let hinted = false;
function speakFailed(err) {
  const msg = speakHint(err);
  if (!msg || hinted) return;
  hinted = true;
  const el = document.createElement("div");
  el.className = "speak-hint mo-fade-in";
  el.setAttribute("role", "status");
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 9000);
}
function stopAudio() {
  speech.stop();
  if (currentAudio) { currentAudio.pause(); currentAudio = null; }
  releaseAudio();
}

// in-flight chat turns; a reply for a chat the user has left is "stale"
const turns = createTurns();

const ctx = {
  store, api, turns,
  get ws() { return ws; },
  speak, speakStream, speakFailed, stopAudio, speech,
  nav,
  // The one navigation model (nav.js): goto opens a view, back goes up exactly one
  // level (a drill-down first, then the view you came from), never past Home.
  goto: (v) => { nav.go(v); store.set({ view: v }); },
  back: () => { const r = nav.back(); if (r === "view") store.set({ view: nav.view }); return r; },
  home: () => ctx.goto(HOME),
  openSettings: (section) => settings && settings.open(section),
  showSettingsTab: (t) => settings && settings.show(t),
  closeSettings: () => settings && settings.close(),
  startTour: () => startTour(ctx),
  setUpdate: (u) => paintUpdate(u),
  setSync: (s) => paintSync(s),
};

ctx.wake = createWake(ctx);              // "Hey IO": indicator, holds, wake handling
ctx.wake.attachSpeech(speech);

// Memory-sync dot in the topbar; Settings → Account has the detail.
function paintSync(s) {
  store.set({ sync: s });
  const dot = document.getElementById("sync-dot");
  if (!dot) return;
  const m = syncMessage(s);
  dot.hidden = !s || !s.enabled;
  dot.dataset.state = m.state;
  dot.title = m.text;
}
async function checkSync() {
  try { paintSync(await api.sync()); } catch { /* offline, or an older server */ }
}

// "Update available" pill in the topbar; Settings → Updates has the detail.
function paintUpdate(u) {
  store.set({ update: u });
  const pill = document.getElementById("update-pill");
  if (!pill) return;
  const on = !!(u && u.enabled !== false && u.available);
  pill.hidden = !on;
  if (on) pill.textContent = `Update available · ${u.behind}`;
}
// One-shot note after a launch-time auto-update (✓ Updated to abc1234), or a
// plain "couldn't update" if it rolled back; the pill takes over after 8 s.
async function showUpdateNotice() {
  try {
    const n = await api.updateNotice();
    const pill = document.getElementById("update-pill");
    if (!n || !n.kind || !pill) return;
    pill.hidden = false;
    pill.textContent = n.kind === "updated" ? `✓ Updated to ${n.sha}` : "Update didn't apply · running the previous version";
    pill.title = n.kind === "updated" ? (n.subjects || []).join(" · ") : (n.detail || "");
    setTimeout(() => paintUpdate(store.get().update), 8000);
  } catch { /* an older server */ }
}
async function checkUpdate() {
  try { paintUpdate(await api.update()); } catch { /* offline, or an older server */ }
}

// A reply belongs to the chat it was sent from. If the user has since started
// or opened another chat, the service has already saved it in its own
// conversation: refresh the history, never render it here or adopt its id.
function isStale(turn, frame) {
  if (!turns.isStale(turn)) return false;
  const cid = frame && frame.conversation_id;
  return !(cid != null && cid === store.get().conversationId);
}

// `turn` is passed by the HTTP fallback; /ws frames close the oldest turn.
function handleTurn(frame, turn) {
  const t = turns.finish(turn);
  if (isStale(t, frame)) { ctx.onStale && ctx.onStale(frame); return; }
  // a planet was restyled: an open galaxy view re-reads its themes
  for (const c of frame.cards || []) {
    if (c.type === "galaxy_theme") window.dispatchEvent(new CustomEvent("io:galaxy-theme", { detail: c }));
  }
  // "always" speaks typed replies too; a spoken command's reply is spoken by the wake path
  if (shouldSpeakTyped(store.get().autoSpeak, frame, ctx._voiceTurn)) speakStream(frame.text);
  if (ctx.wake) ctx.wake.onReply(frame);     // a spoken command's reply is spoken back
  const gc = (frame.cards || []).find((c) => c.type === "gallery");
  if (gc) { store.set({ view: "library", gallery: gc }); return; }
  ctx.onTurn && ctx.onTurn(frame);
}
ctx.handleTurn = handleTurn;

// The one error path: an `error` frame (or a dropped socket, or a failed HTTP
// turn) closes its turn; if it belongs to the current chat, whichever view
// is mounted shows it through ctx.onTurnError (conversation: a calm line;
// galaxy: a toast).
function handleError(frame, turn) {
  const t = turns.finish(turn);
  if (isStale(t, null)) { ctx.onStale && ctx.onStale(frame); return; }
  ctx.onTurnError && ctx.onTurnError({ ...frame, type: "error" });
}
ctx.handleError = handleError;

// View changes use the Kinetic-type motion (motion.js): the old view's rows
// lift out, then the new view mounts; Nexus fades in its own place and the
// rows rise after it. Reduced motion → short fades (motion.js decides).
let routeSeq = 0;
function route() {
  const view = document.getElementById("view");
  const seq = ++routeSeq;

  const mount = () => {
    if (seq !== routeSeq) return;          // a newer navigation won
    if (typeof view._cleanup === "function") {
      try { view._cleanup(); } catch { /* ignore */ }
    }
    view._cleanup = null;
    view.innerHTML = "";
    const status = document.getElementById("status");
    if (status) status.innerHTML = "";
    stopAudio();
    const name = store.get().view;
    (VIEWS[name] || VIEWS.standby)(view, ctx);
    document.getElementById("win").dataset.view = name;
    enterView(view);
  };

  if (!view.firstElementChild) { mount(); return; }
  leaveView(view).then(mount, mount);
}

let lastView = store.get().view;
store.subscribe((s) => {
  if (s.view !== nav.view) nav.go(s.view);     // a direct store.set({view}) joins the trail too
  if (s.view !== lastView) { lastView = s.view; route(); }
});
paintNav(nav, ctx);

// --- frameless pywebview window controls --------------------------------
function wv() { return window.pywebview && window.pywebview.api; }

const winMin = document.getElementById("win-min");
const winFull = document.getElementById("win-full");
const winClose = document.getElementById("win-close");
winMin.innerHTML = icon("minus", { size: 14 });
winClose.innerHTML = icon("x", { size: 14 });

function setFullscreen(on) {
  document.documentElement.dataset.fullscreen = on ? "1" : "";
  winFull.innerHTML = icon(on ? "cornersIn" : "cornersOut", { size: 13 });
  winFull.title = on ? "Exit fullscreen" : "Fullscreen";
}
setFullscreen(false);

winMin.onclick = () => wv() && wv().minimize();
winClose.onclick = () => (wv() ? wv().close() : window.close());
async function toggleFull() {
  if (!wv()) return;
  try { setFullscreen(await wv().toggle_fullscreen()); }
  catch { /* older api: assume it flipped */ setFullscreen(document.documentElement.dataset.fullscreen !== "1"); }
}
winFull.onclick = toggleFull;

// Account (bottom left): settings + IO configuration in one panel.
document.getElementById("account").onclick = () => settings.toggle();
api.standby().then((d) => {
  const n = String((d && d.greeting_name) || "").trim();
  if (n && n !== "there") document.getElementById("account-av").textContent = n[0].toUpperCase();
}).catch(() => { /* keeps "IO" */ });

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    stopAudio();
    if (!document.getElementById("settings").hidden) { settings.close(); return; }
    if (!e.defaultPrevented) ctx.back();
    return;
  }
  // Alt+← is Back everywhere (Esc too); Alt+Home goes Home
  if (e.altKey && e.key === "ArrowLeft") { e.preventDefault(); ctx.back(); return; }
  if (e.altKey && e.key === "Home") { e.preventDefault(); ctx.home(); return; }
  // Alt+Enter — toggle fullscreen (Alt+Space stays reserved for voice)
  if (e.altKey && (e.key === "Enter" || e.code === "NumpadEnter")) {
    e.preventDefault();
    toggleFull();
  }
});

// the mouse's back button
window.addEventListener("mouseup", (e) => { if (e.button === 3) { e.preventDefault(); ctx.back(); } });

async function applyWindowEffects() {
  try {
    const eff = wv() && wv().effects ? await wv().effects() : null;
    document.documentElement.dataset.acrylic = eff && eff.acrylic ? "1" : "0";
  } catch { document.documentElement.dataset.acrylic = "0"; }
  try {
    if (wv() && wv().is_fullscreen) setFullscreen(await wv().is_fullscreen());
  } catch { /* keep current */ }
}

window.addEventListener("DOMContentLoaded", async () => {
  window.__ctx = ctx;
  // the small always-on-top tasks window: just the task list, no shell
  if (location.hash === "#tasks") {
    document.documentElement.dataset.mode = "tasks";
    store.set({ view: "tasks" });
    route();
    return;
  }
  let prefs = {};
  try { prefs = await api.uiPrefs(); } catch { /* older server */ }
  mountSidebar(ctx, { saved: prefs.sidebar });
  applyWindowEffects();
  setTimeout(applyWindowEffects, 800);   // the backdrop is applied on 'shown'
  settings = Settings(
    document.getElementById("settings"),
    document.getElementById("settings-scrim"),
    ctx,
  );
  // An AI export dropped anywhere (e.g. onto the chat) opens Account → Import
  // with that file. The Import tab's own drop zone handles its drops itself.
  window.addEventListener("dragover", (e) => {
    if (e.dataTransfer && [...e.dataTransfer.types].includes("Files")) e.preventDefault();
  });
  window.addEventListener("drop", (e) => {
    const f = e.dataTransfer && e.dataTransfer.files[0];
    if (!f || e.defaultPrevented) return;
    e.preventDefault();
    if (looksLikeExport(f.name)) settings.openImport(f);
  });
  ws = api.connectWs((frame) => {
    if (frame.type === "_open") store.set({ connection: "connected" });
    else if (frame.type === "_close") {
      store.set({ connection: "disconnected" });
      // nothing in flight will be answered on a dropped socket
      if (turns.clear()) ctx.onTurnError && ctx.onTurnError({ type: "error", message: "Lost the connection to IO. Try that again in a moment." });
    }
    else if (frame.type === "progress") {
      if (!turns.isStale(turns.head())) ctx.onProgress && ctx.onProgress(frame);
    }
    else if (frame.type === "answer") handleTurn(frame);
    else if (frame.type === "error") handleError(frame);
  });
  try {
    const vh = await api.voiceHealth();
    // whisper is enough for voice input; the spoken voice needs its one-time
    // download (Settings → Voice) and replies stay text until then
    store.set({ voiceOk: !!vh.whisper, voiceReason: vh.reason || null });
  } catch { /* keep voiceOk false */ }
  try {
    const stt = await api.sttMode();
    // real-time streaming still needs a working mic; voiceOk from whisper is
    // the batch fallback, so treat either as "voice usable"
    store.set({
      sttStreaming: !!stt.streaming,
      sttProvider: stt.provider || "whisper",
      silenceStopS: typeof stt.silence_stop_s === "number" ? stt.silence_stop_s : 1.2,
      autoSend: stt.auto_send !== false,
      autoSpeak: stt.auto_speak || "always",       // [ui] auto_speak from the config
      voiceOk: store.get().voiceOk || !!stt.streaming,
    });
  } catch { /* keep defaults */ }
  try {
    // resume the service's active chat (same 30-min rule as a send with no id);
    // not the history head: that list hides an empty "New chat"
    const a = await api.activeConversation();
    if (a.conversation_id) store.set({ conversationId: a.conversation_id, conversationTitle: a.title || null });
  } catch { /* fresh */ }
  route();
  // first launch: the walkthrough (Account → Settings replays it)
  api.uiPrefs().then((p) => { if (shouldStart(p)) startTour(ctx); }).catch(() => { /* older server */ });
  document.getElementById("update-pill").onclick = () => settings.open();
  checkSync();
  setInterval(checkSync, 30 * 1000);
  showUpdateNotice();
  setTimeout(checkUpdate, 20000);           // after the service's first fetch
  setInterval(checkUpdate, 10 * 60 * 1000);
});
