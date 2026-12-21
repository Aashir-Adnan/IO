// Motion lab controller. Owns the mock IO screen's state (view, mode,
// panel, modal) and hands each change to the active theme module, which
// decides only HOW it moves. Theme contract (see orbit.js for a commented
// example):
//
//   export default {
//     id, name, line, spec: [[label, value], …], thinking: "<markup>",
//     view(ctx, to)               → Promise   change view (calls ctx.swap)
//     mode(ctx, mode, prev)       → Promise   react around Nexus
//     surface(ctx, el, open, kind)→ Promise   panel ("panel") or modal ("modal")
//     list(ctx, items)            → Promise   list / card entrance
//   }
//
// Lab-only: frame timing, slow-mo, the reduced-motion toggle.

import { kit, anim, settle, measure, wait } from "./kit.js";
import { BlackHole } from "../../components/blackhole.js";

const ALL = ["orbit", "liquid", "depth", "instrument", "breath", "kinetic"];
const loaded = await Promise.allSettled(ALL.map(id => import(`./${id}.js`)));
loaded.forEach((r, i) => { if (r.status === "rejected") console.error(`theme ${ALL[i]} failed to load`, r.reason); });
const THEMES = Object.fromEntries(ALL.map((id, i) => [id, loaded[i].value?.default]).filter(([, t]) => t));
const IDS = Object.keys(THEMES);

const $ = s => document.querySelector(s);
const io = $("#io"), layer = $("#nexus"), host = layer.querySelector(".nx-host");
const params = new URLSearchParams(location.search);
// ?embed: only the mock window, filling the frame (used by compare.html)
if (params.has("embed")) document.body.classList.add("embed");
const mq = matchMedia("(prefers-reduced-motion: reduce)");
const STATUS = { standby: "Standby", listening: "Listening", thinking: "Thinking", researching: "Searching the web", speaking: "Replying" };

const st = { theme: null, view: "home", mode: "standby", panel: false, modal: false, forceReduced: params.has("reduced"), old: null };

// ── Nexus ────────────────────────────────────────────────────────────────
let nexus = null;
function makeNexus() {
  nexus?.destroy();
  // blackhole.js reads prefers-reduced-motion once, at construction; the
  // demo toggle simulates the OS setting by answering that query.
  const real = window.matchMedia;
  if (kit.reduced) window.matchMedia = q => /reduced-motion/.test(q) ? { matches: true, addEventListener() {} } : real.call(window, q);
  // transparent: alpha follows brightness, so there is no dark rectangle —
  // only the glowing disk adds light over the page. The shadow is then
  // see-through, so .horizon (a black core under the canvas) occludes what
  // falls in, which is what makes it read as a hole rather than an image.
  nexus = BlackHole(host, { variant: "nexus", fill: true, transparent: true, mode: st.mode, fps: 30 });
  window.matchMedia = real;
}

let box = null;   // the layer's current box, relative to .io
const ioRect = () => io.getBoundingClientRect();
function slotBox(view = st.view) {
  const slot = document.querySelector(`.v[data-view="${view}"] .nexus-slot`);
  if (!slot) return null;
  const r = slot.getBoundingClientRect(), o = ioRect();
  return { x: r.left - o.left, y: r.top - o.top, w: r.width, h: r.height };
}
function setBox(b) {
  box = b;
  Object.assign(layer.style, { left: b.x + "px", top: b.y + "px", width: b.w + "px", height: b.h + "px" });
  layer.dataset.size = b.w > 260 ? "lg" : "sm";
}
// A view with no .nexus-slot hides Nexus rather than leaving it over content.
function placeNexus() {
  const b = slotBox();
  layer.style.visibility = b ? "" : "hidden";
  if (b) { settle(layer); layer.style.transform = ""; setBox(b); }
}

// Fly Nexus from its current box to the current view's slot. During the
// flight the canvas renders at the LARGER of the two boxes and is scaled by
// transform (compositor only), so it never upscales a small render or
// reallocates its framebuffer per frame. Width-framed, so scale is uniform
// by width and vertically centred.
async function flyNexus({ duration = 420, easing = "ease", delay = 0, path } = {}) {
  const a = box, b = slotBox();
  if (!a || !b) return;
  const big = a.w >= b.w ? a : b;
  const T = q => { const s = q.w / big.w; return `translate(${q.x - big.x}px, ${q.y + q.h / 2 - (big.y + big.h * s / 2)}px) scale(${s})`; };
  settle(layer);
  setBox(big);
  layer.dataset.size = b.w > 260 ? "lg" : "sm";
  layer.style.transformOrigin = "0 0";
  const frames = path ? path(T(a), T(b), a, b) : [{ transform: T(a) }, { transform: T(b) }];
  await anim(layer, frames, { duration, easing, delay });
  setBox(b); settle(layer); layer.style.transform = "";
}

// ── context handed to themes ─────────────────────────────────────────────
const viewEl = id => document.querySelector(`.v[data-view="${id}"]`);
const ctx = {
  io, nexus: layer, kit, viewEl,
  get view() { return st.view; },
  get mode() { return st.mode; },
  get reduced() { return kit.reduced; },
  get nexusApi() { return nexus; },
  // Show `to`. keep=true leaves the old view visible underneath (for
  // overlapping crossfades) until ctx.drop().
  swap(to, { keep = false } = {}) {
    const from = viewEl(st.view), next = viewEl(to);
    if (from === next) return { from, to: next };
    next.hidden = false;
    if (keep) { from.classList.add("leaving-old"); st.old = from; } else from.hidden = true;
    st.view = to;
    io.dataset.view = to;
    return { from, to: next };
  },
  drop() { if (st.old) { st.old.hidden = true; st.old.classList.remove("leaving-old"); settle(st.old); st.old = null; } },
  flyNexus, placeNexus, slotBox,
  get box() { return box; },
};

// ── actions ──────────────────────────────────────────────────────────────
let queue = Promise.resolve();
function run(label, fn, tail) {
  queue = queue.then(() => measure(`${st.theme.name}: ${label}`, async () => {
    await fn();
  }, tail).then(showHud)).catch(e => console.error(e));
  return queue;
}

async function goView(to) {
  if (to === st.view) return;
  if (st.panel) await toggleSurface("panel");
  if (st.modal) await toggleSurface("modal");
  await st.theme.view(ctx, to);
  ctx.drop();
  [...document.querySelectorAll(".v")].forEach(v => settle(v.querySelectorAll("[data-tier], [data-item]")));
  placeNexus();
}

let levelTimer = 0;
async function setMode(m) {
  if (m === st.mode) return;
  const prev = st.mode;
  st.mode = m;
  nexus.setMode(m);
  // DOM side of a state change. A theme with ownsModeApply runs it itself
  // (e.g. inside a View Transition); otherwise it runs before theme.mode.
  const apply = () => {
    io.dataset.mode = m;
    document.querySelectorAll("[data-status-text]").forEach(e => { e.textContent = STATUS[m]; });
    $("#live").textContent = STATUS[m];
  };
  if (!st.theme.ownsModeApply) apply();
  clearInterval(levelTimer);
  if (m === "listening") {
    let lv = .3;
    levelTimer = setInterval(() => {
      lv += (Math.random() - .45) * .35; lv = Math.max(.05, Math.min(1, lv));
      nexus.setLevel(lv); io.style.setProperty("--level", lv.toFixed(2));
    }, 90);
  } else { nexus.setLevel(.32); io.style.setProperty("--level", ".3"); }
  // thread content follows the state (conversation view)
  const thread = $("#thread");
  thread.querySelector(".msg.thinking")?.remove();
  let added = [];
  if (m === "thinking" || m === "researching") {
    const b = document.createElement("div");
    b.className = "msg io thinking"; b.dataset.item = "";
    b.innerHTML = `<span class="think">${st.theme.thinking}</span>`;
    thread.append(b); added = [b];
  }
  if (m === "speaking" && prev !== "speaking") {
    thread.querySelector(".msg.reply")?.remove();
    const b = document.createElement("div");
    b.className = "msg io reply"; b.dataset.item = "";
    b.textContent = "Sam still has it. Want me to message him now, or keep Friday's reminder?";
    thread.append(b); added = [b];
  }
  if (m === "standby") thread.querySelector(".msg.reply")?.remove();
  const work = [st.theme.mode(ctx, m, prev, apply)];
  if (added.length && st.view === "convo") work.push(st.theme.list(ctx, added));
  await Promise.all(work);
}

async function toggleSurface(kind) {
  const el = kind === "panel" ? $("#panel") : $("#tasks");
  const open = !st[kind];
  const other = kind === "panel" ? "modal" : "panel";
  if (open && st[other]) await toggleSurface(other);
  st[kind] = open;
  const scrim = $("#scrim");
  if (open) { el.hidden = false; scrim.hidden = false; io.dataset.surface = kind; } else delete io.dataset.surface;
  await st.theme.surface(ctx, el, open, kind, scrim);
  if (!open) { el.hidden = true; scrim.hidden = true; }
  settle([el, scrim, ...el.querySelectorAll("[data-item], [data-title], *")]);
}

function replayList() {
  const items = [...viewEl(st.view).querySelectorAll("[data-item]")];
  return st.theme.list(ctx, items).then(() => settle(items));
}

async function tour() {
  for (const v of ["convo", "library", "memory", "home"]) { await goView(v); await wait(500); }
  for (const m of ["listening", "thinking", "researching", "speaking", "standby"]) { await setMode(m); await wait(1200); }
  await toggleSurface("panel"); await wait(700); await toggleSurface("panel");
}

// ── theme switching ──────────────────────────────────────────────────────
function useTheme(id) {
  const T = THEMES[id] || THEMES.orbit;
  document.getAnimations().forEach(a => a.cancel());
  if (st.panel) { st.panel = false; $("#panel").hidden = true; }
  if (st.modal) { st.modal = false; $("#tasks").hidden = true; }
  $("#scrim").hidden = true;
  delete io.dataset.surface;
  document.querySelectorAll("[data-status-text]").forEach(e => { e.className = ""; e.textContent = STATUS[st.mode]; });
  st.theme = T;
  io.dataset.theme = T.id;
  document.querySelectorAll(".think").forEach(t => { t.innerHTML = T.thinking; });
  document.querySelectorAll(".think-slot").forEach(s => { s.innerHTML = `<span class="think">${T.thinking}</span>`; });
  document.querySelectorAll("#themes button").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.id === T.id)));
  $("#tagline b").textContent = T.name;
  $("#tagline span").textContent = T.line;
  $("#spec").innerHTML = T.spec.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
  const u = new URL(location); u.searchParams.set("theme", T.id); history.replaceState(null, "", u);
  placeNexus();
  T.init?.(ctx);
  run("entrance", replayList);
}

function showHud(r) {
  const cls = r.jank ? "bad" : "ok";
  $("#hud").innerHTML = `${r.label}<br>${r.ms} ms · ${r.frames} frames · ${r.fps} fps<br>worst frame ${r.worst} ms · <span class="${cls}">${r.jank} janky</span>`;
}

function setReduced() {
  kit.reduced = mq.matches || st.forceReduced;
  io.toggleAttribute("data-reduced", kit.reduced);
  $("#reducedBtn").setAttribute("aria-pressed", String(kit.reduced));
  makeNexus();
}

// ── wiring ───────────────────────────────────────────────────────────────
$("#themes").innerHTML = IDS.map(id => `<button data-id="${id}" aria-pressed="false">${THEMES[id].name}</button>`).join("");
$("#themes").addEventListener("click", e => { const b = e.target.closest("button"); if (b) useTheme(b.dataset.id); });

function act(a) {
  const [k, v] = a.split(":");
  if (k === "view") return run(`view → ${v}`, () => goView(v));
  if (k === "mode") return run(`mode → ${v}`, () => setMode(v), 900);   // CSS-driven state transitions run ~0.6–1.2 s
  if (k === "panel" || k === "modal") return run(`${k === "panel" ? "Account panel" : "Tasks window"} ${st[k] ? "close" : "open"}`, () => toggleSurface(k));
  if (k === "list") return run("list entrance", replayList);
  if (k === "tour") return run("tour", tour);
}
document.addEventListener("click", e => {
  const b = e.target.closest("[data-act]");
  if (b) { act(b.dataset.act); return; }
  if (e.target.closest("#acct")) act("panel");
  if (e.target.closest("#scrim")) act(st.modal ? "modal" : "panel");
  const tg = e.target.closest(".tg");
  if (tg) { e.preventDefault(); tg.setAttribute("aria-checked", String(tg.getAttribute("aria-checked") !== "true")); st.theme.toggle?.(ctx, tg); }
  const chip = e.target.closest(".chip");
  if (chip) chip.parentElement.querySelectorAll(".chip").forEach(c => c.setAttribute("aria-pressed", String(c === chip)));
});
const KEYS = { 1: "view:home", 2: "view:convo", 3: "view:library", 4: "view:memory", q: "mode:standby", w: "mode:listening",
  e: "mode:thinking", r: "mode:researching", t: "mode:speaking", a: "panel", s: "modal", l: "list", p: "tour" };
document.addEventListener("keydown", e => {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "Escape") { if (st.panel) act("panel"); else if (st.modal) act("modal"); return; }
  if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    const i = IDS.indexOf(st.theme.id) + (e.key === "ArrowRight" ? 1 : -1);
    useTheme(IDS[(i + IDS.length) % IDS.length]); return;
  }
  const a = KEYS[e.key.toLowerCase()]; if (a) act(a);
});
$("#reducedBtn").addEventListener("click", () => { st.forceReduced = !st.forceReduced; setReduced(); });
mq.addEventListener("change", setReduced);
$("#slowBtn").addEventListener("click", e => { kit.speed = kit.speed === 1 ? 4 : 1; e.currentTarget.setAttribute("aria-pressed", String(kit.speed !== 1)); });
new ResizeObserver(() => { if (!layer.getAnimations().length) placeNexus(); }).observe(io);

const now = new Date();
$("#clock").textContent = now.toTimeString().slice(0, 5);
$("#date").textContent = now.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });

io.dataset.view = "home";
setReduced();
useTheme(params.get("theme") || "orbit");

// For automated checks: window.motionDemo.act("view:convo") etc.
window.motionDemo = { act, useTheme, get state() { return { ...st, theme: st.theme.id }; }, log: () => window.__motionLog, done: () => queue };
