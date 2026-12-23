// IO's motion layer: the "Kinetic type" theme (user decision 2026-12-13;
// see docs/design/motion/README.md). The letters move, Nexus stays put:
//  - views: old rows lift out, Nexus fades in its own place first, then the
//    new rows rise and the title cascades letter by letter. Text never rises
//    through Nexus (it arrives from below or beside, into a place that does
//    not overlap Nexus).
//  - state: #win[data-persona] drives CSS (motion.css): the status word waves
//    in weight while IO thinks or searches and follows the voice level while
//    it listens; the clock's weight follows the state. State comes only from
//    deterministic turn stages (progress.js personaMode), never a model.
//  - Account panel: slides in, heading cascades, sections rise.
// Only transform + opacity move (compositor); weight animates on short
// labels only. prefers-reduced-motion → ≤150 ms fades, no letter motion.

export const ease = {
  out: "cubic-bezier(.16,1,.3,1)",        // expo-out: everything that arrives
  in: "cubic-bezier(.3,0,.8,.15)",        // emphasized-accelerate: exits
};

// Durations mirror --dur-* in tokens.css (one scale for CSS and WAAPI).
// A view change must feel instant: the old view is gone in ~150 ms and the new
// one is moving after ~60 ms (it was ~490 ms to first movement, ~1.05 s to settle).
export const DUR = { fast: 120, base: 200, slow: 320 };
const LAND = 60;         // text starts rising once Nexus has begun to fade in
const RISE = DUR.slow + 20;   // rise duration
const STEP = 22;         // list stagger
const CAP = 8;           // …capped, so long lists never drag
const LEAVE = DUR.fast;

export const reduced = () =>
  typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

// ── pure helpers (tested under node) ─────────────────────────────────────
// A damped spring sampled into a CSS linear() easing (transform only).
export function spring({ stiffness = 170, damping = 18, mass = 1 } = {}) {
  const dt = 1 / 120;
  let x = 0, v = 0, t = 0, still = 0;
  const pts = [];
  while (t < 3) {
    v += ((-stiffness * (x - 1) - damping * v) / mass) * dt; x += v * dt; t += dt;
    pts.push([t, x]);
    if (Math.abs(x - 1) < 0.001 && Math.abs(v) < 0.01) { if (++still > 6) break; } else still = 0;
  }
  const step = Math.max(1, Math.floor(pts.length / 48));
  const stops = ["0"];
  for (let i = step; i < pts.length - 1; i += step) stops.push(`${pts[i][1].toFixed(4)} ${((pts[i][0] / t) * 100).toFixed(2)}%`);
  stops.push("1");
  return { easing: `linear(${stops.join(", ")})`, duration: Math.round(t * 1000) };
}

export function staggerDelays(n, { step = STEP, cap = CAP, delay = 0 } = {}) {
  return Array.from({ length: n }, (_, i) => delay + Math.min(i, cap) * step);
}

// Reduced motion: keep opacity, drop every spatial property.
export function reduceFrames(frames) {
  const out = frames.map((f) => ("opacity" in f ? { opacity: f.opacity } : {}));
  return out.every((f) => "opacity" in f) ? out : [{ opacity: 1 }, { opacity: 1 }];
}

const esc = (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c] || c);
export function letterSpans(text) {
  return [...String(text)].map((c, i) =>
    `<b class="k-l" style="--i:${i}">${c === " " ? "&nbsp;" : esc(c)}</b>`).join("");
}

// ── animation primitives ─────────────────────────────────────────────────
export function anim(el, frames, opts = {}) {
  if (!el || !el.animate) return Promise.resolve();
  let o = { fill: "both", ...opts };
  if (reduced()) { frames = reduceFrames(frames); o = { ...o, duration: Math.min(150, o.duration ?? 150), delay: 0, easing: "linear" }; }
  const a = el.animate(frames, o);
  return a.finished.then(() => a.cancel(), () => {});   // hand styles back to CSS
}

export function stagger(els, frames, { step = STEP, cap = CAP, delay = 0, ...o } = {}) {
  const d = staggerDelays(els.length, { step, cap, delay });
  return Promise.all([...els].map((el, i) => anim(el, frames, { ...o, delay: d[i] })));
}

const riseFrames = [{ transform: "translateY(16px)", opacity: 0 }, { transform: "none", opacity: 1 }];
export const rise = (els, o = {}) => stagger(els, riseFrames, { duration: RISE, easing: ease.out, ...o });

// Title cascade: letters rise and fade in. Transform + opacity only: animating
// the variable-font weight changes glyph advance, i.e. forces a layout every
// frame (measured: the Account panel dropped 8 frames in 60 because of it).
// Text is restored afterwards so nothing else ever sees the spans.
export function cascade(el, { delay = 0 } = {}) {
  if (!el || reduced() || el.children.length) return Promise.resolve();
  const text = el.textContent;
  if (!text.trim() || text.length > 80) return Promise.resolve();
  el.innerHTML = letterSpans(text);
  const restore = () => { if (el.querySelector(".k-l")) el.textContent = text; };
  return stagger(el.children, [
    { transform: "translateY(.55em)", opacity: 0 },
    { transform: "none", opacity: 1 },
  ], { duration: 480, easing: ease.out, step: 14, cap: 40, delay }).then(restore, restore);
}

// ── views ────────────────────────────────────────────────────────────────
// Parts of a view by tier (structure → detail). Nexus hosts are their own
// tier: they appear first and never move.
const NEXUS = ".standby-orb, .ch-orb, .listening-orb";
const TIERS = [
  ".convo-side, .lib-nav, .inspector-slot",
  ".standby-clock, .convo-head .ch-title, .convo-head .ch-meta, .lib-crumb, .records-head, .thread, .listening-head",
  ".standby-foot, .convo-composer, .lib-ask, .records-filters, .records-collections, .listening-hint",
  ".standby-widgets > *, .history-list > *, .lib-grid > *, .records-list > *, .chips",
];
const TITLES = ".convo-head .ch-title, .records-head h1";
const LATE = ".standby-widgets > *, .history-list > *, .lib-grid > *, .records-list > *, .thread > *";

export function leaveView(view) {
  const parts = [...view.querySelectorAll(TIERS.join(", "))];
  const nexus = [...view.querySelectorAll(NEXUS)];
  return Promise.all([
    stagger(parts.reverse(), [{ transform: "none", opacity: 1 }, { transform: "translateY(-8px)", opacity: 0 }],
      { duration: LEAVE, easing: ease.in, step: 8, cap: 4, fill: "forwards" }),
    stagger(nexus, [{ opacity: 1 }, { opacity: 0 }], { duration: LEAVE, easing: "linear", step: 0, fill: "forwards" }),
  ]);
}

let lateObserver = null;
export function enterView(view) {
  lateObserver?.disconnect();
  const nexus = view.querySelectorAll(NEXUS);
  stagger(nexus, [{ opacity: 0, transform: "scale(.96)" }, { opacity: 1, transform: "none" }],
    { duration: DUR.slow, easing: ease.out, step: 0 });
  const seen = new Set();
  TIERS.forEach((sel, i) => {
    const els = [...view.querySelectorAll(sel)].filter((e) => !seen.has(e));
    els.forEach((e) => seen.add(e));
    rise(els, { delay: LAND + i * 36, step: i === 3 ? STEP : 0 });
  });
  view.querySelectorAll(TITLES).forEach((t) => cascade(t, { delay: LAND + 60 }));
  // Lists that load after mount (widgets, history, records) rise as they
  // arrive, for the first moment after the view opens.
  if (typeof MutationObserver === "function" && !reduced()) {
    const t0 = performance.now();
    let n = 0;
    lateObserver = new MutationObserver((recs) => {
      if (performance.now() - t0 > 1500) { lateObserver.disconnect(); return; }
      const added = recs.flatMap((r) => [...r.addedNodes]).filter((x) => x.nodeType === 1 && x.matches?.(LATE) && !seen.has(x));
      added.forEach((x) => seen.add(x));
      if (added.length) rise(added, { delay: Math.max(0, LAND - (performance.now() - t0)) + Math.min(n++, 3) * STEP });
    });
    lateObserver.observe(view, { childList: true, subtree: true });
  }
}

// ── Account panel ────────────────────────────────────────────────────────
export function panelIn(el) {
  anim(el, [{ transform: "translateX(-100%)" }, { transform: "none" }], { duration: 380, easing: ease.out, fill: "none" });
  cascade(el.querySelector(".settings-head h2"), { delay: 100 });
  rise(el.querySelectorAll(".set-list > *"), { delay: 120, cap: 8 });
}
// The scrim fades with the panel instead of popping (opacity only).
export function fadeScrim(scrim, show) {
  scrim.hidden = false;
  if (reduced()) return Promise.resolve();
  const f = [{ opacity: 0 }, { opacity: 1 }];
  return scrim.animate(show ? f : f.slice().reverse(),
    { duration: show ? DUR.base : DUR.fast, easing: show ? ease.out : ease.in, fill: "none" }).finished.catch(() => {});
}
export function panelOut(el) {
  return anim(el, [{ transform: "none" }, { transform: "translateX(-100%)" }], { duration: 240, easing: ease.in, fill: "forwards" });
}

// ── persona state (CSS reacts: motion.css) ───────────────────────────────
export function personaState(mode) {
  const win = document.getElementById("win");
  if (win) win.dataset.persona = mode || "standby";
}
export function voiceLevel(v) {
  document.getElementById("win")?.style.setProperty("--level", Math.max(0, Math.min(1, v)).toFixed(2));
}
// The status word: split into letters so CSS can wave / weight them.
// Plain text when reduced (CSS has nothing to animate then anyway).
export function statusWord(el, text) {
  if (!el) return;
  if (!text || reduced()) { el.textContent = text || ""; return; }
  if (el.dataset.word === text) return;
  el.dataset.word = text;
  el.innerHTML = letterSpans(text);
  stagger(el.children, [{ transform: "translateY(.5em)", opacity: 0 }, { transform: "none", opacity: 1 }],
    { duration: 420, easing: ease.out, step: 26, cap: 20 });
}
