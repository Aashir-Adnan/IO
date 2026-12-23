// Shared micro-interactions (rules: .claude/knowledge/motion-rules.md). Transform/opacity
// only (paint-only stroke on ≤24px check icons excepted); durations/easings from tokens;
// state is set first and the motion follows, so nothing blocks input and anything can be
// interrupted. Styles: fx.css. Pure parts are tested under node (tests/test_frontend_fx.py).
import { anim, ease, DUR } from "./motion.js";

// Hold-to-confirm: press and hold `ms` to run onConfirm; releasing early cancels. Works for
// pointer and Space/Enter. A plain click only shows the hint (title).
export function holdToConfirm(el, onConfirm, { ms = 600 } = {}) {
  let t = 0;
  const stop = () => { clearTimeout(t); t = 0; el.classList.remove("holding"); };
  const start = () => {
    if (t) return;
    el.style.setProperty("--hold-ms", `${ms}ms`);
    el.classList.add("holding");
    t = setTimeout(() => { stop(); onConfirm(); }, ms);
  };
  el.classList.add("hold");
  el.addEventListener("pointerdown", (e) => { if (e.button === 0) start(); });
  for (const ev of ["pointerup", "pointerleave", "pointercancel", "blur"]) el.addEventListener(ev, stop);
  el.addEventListener("keydown", (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); start(); } });
  el.addEventListener("keyup", stop);
  return stop;
}

// FLIP: measure, change the DOM, then glide whatever moved (and is on screen) from its old
// spot. Keys let rebuilt nodes match their old selves (default: the node itself).
export function flip(parent, mutate, key = (e) => e) {
  const before = new Map([...parent.children].map((c) => [key(c), c.getBoundingClientRect()]));
  mutate();
  const vh = innerHeight;
  for (const c of parent.children) {
    const b = before.get(key(c));
    if (!b) continue;
    const a = c.getBoundingClientRect();
    const dx = b.left - a.left, dy = b.top - a.top;
    if ((dx || dy) && a.bottom > 0 && a.top < vh) anim(c, [{ transform: `translate(${dx}px,${dy}px)` }, { transform: "none" }], { duration: DUR.base, easing: ease.out });
  }
}

// Delete collapse: the row folds away, then the list closes the gap. Call after the real
// delete succeeded; `after` runs once it is gone.
export async function collapse(el, after) {
  const p = el.parentElement;
  await anim(el, [{ opacity: 1, transform: "none" }, { opacity: 0, transform: "scale(.96)" }], { duration: DUR.fast, easing: ease.in, fill: "forwards" });
  if (p) flip(p, () => el.remove()); else el.remove();
  after && after();
}

// Odometer: each digit is a 0-9 column that slides to its value. Same shape → digits roll;
// different shape → rebuilt, rolling in from 0. Text outside digits is plain.
const esc = (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c] || c);
const isD = (c) => c >= "0" && c <= "9";
export function roll(el, value) {
  const s = String(value), old = el.dataset.v;
  if (old === s) return;
  el.dataset.v = s;
  el.setAttribute("aria-label", s);
  const shape = (x) => x.replace(/\d/g, "0");
  if (old === undefined || shape(old) !== shape(s)) {
    el.innerHTML = [...s].map((c) => isD(c) ? `<span class="dg" style="--d:0" aria-hidden="true"><i>0\n1\n2\n3\n4\n5\n6\n7\n8\n9</i></span>` : `<span aria-hidden="true">${esc(c)}</span>`).join("");
  }
  const go = () => [...el.children].forEach((n, i) => isD(s[i]) && n.style.setProperty("--d", s[i]));
  typeof requestAnimationFrame === "function" ? requestAnimationFrame(go) : go();
}

// Check mark that draws itself: the circle closes, the tick follows (CSS keys on aria-pressed).
export const checkSvg = (size = 16) =>
  `<svg class="chk" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9" pathLength="1"/><path d="M7.5 12.5l3 3 6-6.5" pathLength="1"/></svg>`;

// Skeleton rows while a list loads (the real rows then rise in via motion.js).
export const skeleton = (n = 6, cls = "") => `<div class="skel-list" aria-hidden="true">${`<div class="skel ${cls}"></div>`.repeat(n)}</div>`;
