// Shared motion helpers for the motion-theme lab. Every theme animates
// through these so reduced motion, slow-mo and frame measurement apply
// uniformly. Animate transform / opacity (compositor) wherever possible.
//
// Lift into the app as-is: nothing here knows about the lab page.

export const kit = {
  reduced: false,   // set by the page (prefers-reduced-motion OR the demo toggle)
  speed: 1,         // slow-mo multiplier (lab only)
};

// ── easing ────────────────────────────────────────────────────────────────
export const ease = {
  out:      "cubic-bezier(.22,.61,.36,1)",
  in:       "cubic-bezier(.55,0,1,.45)",
  inOut:    "cubic-bezier(.65,0,.35,1)",
  emphOut:  "cubic-bezier(.05,.7,.1,1)",     // M3 emphasized decelerate (enter)
  emphIn:   "cubic-bezier(.3,0,.8,.15)",     // M3 emphasized accelerate (exit)
  expoOut:  "cubic-bezier(.16,1,.3,1)",
  sine:     "cubic-bezier(.37,0,.63,1)",
};

// A damped spring sampled into a CSS linear() easing. Returns
// { easing, duration } — the duration is the spring's settle time.
// Use on transform only: overshoot on opacity flickers.
const springCache = new Map();
export function spring({ stiffness = 170, damping = 18, mass = 1 } = {}) {
  const key = `${stiffness}/${damping}/${mass}`;
  if (springCache.has(key)) return springCache.get(key);
  const dt = 1 / 120;
  let x = 0, v = 0, t = 0;
  const pts = [];
  let still = 0;
  while (t < 3) {
    const a = (-stiffness * (x - 1) - damping * v) / mass;
    v += a * dt; x += v * dt; t += dt;
    pts.push([t, x]);
    if (Math.abs(x - 1) < 0.001 && Math.abs(v) < 0.01) { if (++still > 6) break; } else still = 0;
  }
  const dur = t;
  const step = Math.max(1, Math.floor(pts.length / 48));
  const stops = ["0"];
  for (let i = step; i < pts.length - 1; i += step) {
    stops.push(`${pts[i][1].toFixed(4)} ${((pts[i][0] / dur) * 100).toFixed(2)}%`);
  }
  stops.push("1");
  const out = { easing: `linear(${stops.join(", ")})`, duration: Math.round(dur * 1000) };
  springCache.set(key, out);
  return out;
}

// ── animation primitives ──────────────────────────────────────────────────
// Strip spatial properties from keyframes for reduced motion: keep opacity
// (and colour), drop transform/clip-path/filter. Duration capped at 150 ms.
function reduce(frames) {
  const keep = ["opacity", "offset", "color", "backgroundColor", "borderColor"];
  const out = frames.map(f => Object.fromEntries(Object.entries(f).filter(([k]) => keep.includes(k))));
  return out.some(f => "opacity" in f) ? out : [{ opacity: 1 }, { opacity: 1 }];
}

export function anim(el, frames, opts = {}) {
  if (!el) return Promise.resolve();
  let o = typeof opts === "number" ? { duration: opts } : { ...opts };
  o.fill ??= "both";
  if (kit.reduced) {
    frames = reduce(frames);
    o = { ...o, duration: Math.min(150, o.duration ?? 150), delay: 0, easing: "linear" };
  }
  o.duration = (o.duration ?? 300) * kit.speed;
  o.delay = (o.delay ?? 0) * kit.speed;
  const a = el.animate(frames, o);
  return a.finished.catch(() => {}).then(() => a);
}

// Clear the fill of finished animations so styles return to the stylesheet.
export function settle(els) {
  for (const el of [].concat(els)) el?.getAnimations?.().forEach(a => a.cancel());
}

// Stagger: same keyframes over a list, `step` ms apart, capped at `cap`
// items (the rest start together) so long lists never drag.
export function stagger(els, frames, { step = 40, cap = 8, delay = 0, ...o } = {}) {
  els = [...els];
  return Promise.all(els.map((el, i) =>
    anim(el, typeof frames === "function" ? frames(el, i) : frames,
      { ...o, delay: delay + Math.min(i, cap) * step })));
}

// FLIP: el has already moved to its final box; animate from `first` rect.
export function flip(el, first, opts = {}) {
  const last = el.getBoundingClientRect();
  if (!first || !last.width) return Promise.resolve();
  const dx = first.left - last.left, dy = first.top - last.top;
  const sx = first.width / last.width, sy = first.height / last.height;
  const s = opts.uniform ? Math.min(sx, sy) : null;
  const from = `translate(${dx + (first.width - last.width * (s ?? sx)) / 2}px, ${dy + (first.height - last.height * (s ?? sy)) / 2}px) scale(${s ?? sx}, ${s ?? sy})`;
  el.style.transformOrigin = "0 0";
  const { frames: mk, uniform, ...o } = opts;
  const frames = mk ? mk(from) : [{ transform: from }, { transform: "none" }];
  return anim(el, frames, o);
}

// The view's parts, by tier (1 structure … 4 detail), for choreography.
export function tiers(view) {
  const t = [1, 2, 3, 4].map(n => [...view.querySelectorAll(`[data-tier="${n}"]`)]);
  return { t1: t[0], t2: t[1], t3: t[2], t4: t[3], all: t.flat(), items: [...view.querySelectorAll("[data-item]")] };
}

// Centre of an element relative to another (for "pull toward Nexus").
export function vectorTo(el, target) {
  const a = el.getBoundingClientRect(), b = target.getBoundingClientRect();
  return { x: (b.left + b.width / 2) - (a.left + a.width / 2), y: (b.top + b.height / 2) - (a.top + a.height / 2) };
}

export const wait = ms => new Promise(r => setTimeout(r, ms * kit.speed));

// ── frame timing ──────────────────────────────────────────────────────────
// Records rAF deltas while `work` runs (+ a short tail). Jank = frames over
// 25 ms (a dropped frame at 60 Hz is ~33 ms; 25 catches near-misses).
export async function measure(label, work, tail = 60) {
  const deltas = [];
  let last = performance.now(), on = true;
  const tick = now => { deltas.push(now - last); last = now; if (on) requestAnimationFrame(tick); };
  requestAnimationFrame(t => { last = t; requestAnimationFrame(tick); });
  const t0 = performance.now();
  try { await work(); } finally {
    await new Promise(r => setTimeout(r, tail));
    on = false;
  }
  const dur = performance.now() - t0;
  const n = deltas.length || 1;
  const avg = deltas.reduce((a, b) => a + b, 0) / n;
  const rec = {
    label, ms: Math.round(dur), frames: deltas.length,
    fps: Math.round(1000 / avg), worst: Math.round(Math.max(0, ...deltas)),
    jank: deltas.filter(d => d > 25).length,
  };
  (window.__motionLog ||= []).push(rec);
  return rec;
}
