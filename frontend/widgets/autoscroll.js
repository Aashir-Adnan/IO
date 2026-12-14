// Slow auto-scroll for widget cards whose content is taller than the card:
// hold at the top, creep down, hold at the bottom, then reset to the top.
// Pauses while the pointer is over the card; off under reduced motion.

export const SPEED = 14;            // px per second
export const HOLD_TOP_MS = 3000;
export const HOLD_END_MS = 2200;

// Pure timing step. state = { phase: "top"|"scroll"|"end", t: ms in phase, y }.
export function step(s, dtMs, overflow) {
  if (overflow <= 1) return { phase: "top", t: 0, y: 0 };
  let { phase, t, y } = s;
  y = Math.min(y, overflow);
  t += dtMs;
  if (phase === "top" && t >= HOLD_TOP_MS) { phase = "scroll"; t = 0; }
  else if (phase === "scroll") {
    y = Math.min(overflow, y + (SPEED * dtMs) / 1000);
    if (y >= overflow) { phase = "end"; t = 0; }
  } else if (phase === "end" && t >= HOLD_END_MS) { phase = "top"; t = 0; y = 0; }
  return { phase, t, y };
}

// One shared ticker drives every registered element.
const items = new Set();
let timer = null;
const TICK = 50;

function tick() {
  for (const it of items) {
    const el = it.el;
    if (!el.isConnected) { items.delete(it); continue; }
    if (it.hover || el.contains(document.activeElement)) continue;   // reading or typing
    const overflow = el.scrollHeight - el.clientHeight;
    const prev = it.s.phase;
    it.s = step(it.s, TICK, overflow);
    if (prev === "end" && it.s.phase === "top") {
      el.classList.add("as-reset");                    // brief fade on the jump back
      setTimeout(() => el.classList.remove("as-reset"), 320);
    }
    el.scrollTop = it.s.y;
  }
  if (!items.size) { clearInterval(timer); timer = null; }
}

export function autoScroll(el) {
  if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return () => {};
  const it = { el, s: { phase: "top", t: 0, y: 0 }, hover: false };
  // pause under the pointer; carry on from wherever the user scrolled to
  const on = () => { it.hover = true; };
  const off = () => { it.hover = false; it.s = { ...it.s, y: el.scrollTop }; };
  el.addEventListener("pointerenter", on);
  el.addEventListener("pointerleave", off);
  items.add(it);
  if (!timer) timer = setInterval(tick, TICK);
  return () => {
    items.delete(it);
    el.removeEventListener("pointerenter", on);
    el.removeEventListener("pointerleave", off);
  };
}
