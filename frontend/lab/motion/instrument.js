// Theme: Instrument (precision / HUD). Crisp, fast, linear-feeling: a scan
// line wipes the new view in, corner brackets lock onto Nexus, labels decode,
// surfaces open like a CRT (line → plane). Nothing overshoots. Durations
// stay at 120–260 ms so the UI feels instant but legible.
import { anim, stagger, ease, kit } from "./kit.js";

const SNAP = "cubic-bezier(.2, 0, 0, 1)";   // sharp decelerate
const GLYPHS = "▖▗▘▙▚▛▜▝▞▟░▒/\\<>=+";

// Decode a label: random glyphs resolving left → right over `ms`.
function decode(el, text, ms = 260) {
  if (kit.reduced) { el.textContent = text; return Promise.resolve(); }
  const t0 = performance.now(), dur = ms * kit.speed;
  return new Promise(res => {
    const step = now => {
      const k = Math.min(1, (now - t0) / dur), n = Math.floor(k * text.length);
      el.textContent = text.slice(0, n) + [...text.slice(n)].map(c => c === " " ? " " : GLYPHS[(Math.random() * GLYPHS.length) | 0]).join("");
      if (k < 1) requestAnimationFrame(step); else { el.textContent = text; res(); }
    };
    requestAnimationFrame(step);
  });
}

const wipe = (els, o = {}) => stagger(els,
  [{ clipPath: "inset(0 100% 0 0)", opacity: .4 }, { clipPath: "inset(0 0 0 0)", opacity: 1 }],
  { duration: 160, easing: SNAP, step: 28, cap: 10, ...o });

export default {
  id: "instrument",
  name: "Instrument",
  line: "Precision. A HUD: scan-line wipes, brackets that lock on, labels that decode. Fast, no overshoot.",
  thinking: "<i></i><i></i><i></i><i></i><i></i>",
  spec: [
    ["Easing", "cubic-bezier(.2,0,0,1) and linear; never overshoots"],
    ["View", "scan line sweeps down (260 ms) revealing the new view; Nexus snaps over in 220 ms; rows wipe in left → right"],
    ["State", "label decodes; tick ring steps (listening: level ticks, thinking: stepped rotation, researching: radar sweep)"],
    ["Panel", "clip-path wipe from the left edge, 200 ms; rows follow 28 ms apart"],
    ["Modal", "CRT open: a line, then the plane (300 ms)"],
    ["List", "clip-path wipes, 160 ms, 28 ms stagger"],
    ["Reduced", "no wipes or decode: 100 ms fades; ticks still"],
  ],

  async view(ctx, to) {
    const { from, to: next } = ctx.swap(to, { keep: true });
    next.classList.add("ins-cover");
    const scan = document.createElement("i");
    scan.className = "ins-scan";
    ctx.io.querySelector(".views").append(scan);
    const items = [...next.querySelectorAll("[data-item]")];
    await Promise.all([
      anim(next, [{ clipPath: "inset(0 0 100% 0)" }, { clipPath: "inset(0 0 0% 0)" }], { duration: 260, easing: SNAP }),
      anim(scan, [{ transform: "translateY(0)", opacity: 1 }, { transform: `translateY(${next.clientHeight}px)`, opacity: 1, offset: .96 }, { opacity: 0 }],
        { duration: 260, easing: SNAP }),
      anim(from, [{ opacity: 1 }, { opacity: 0 }], { duration: 120, delay: 140, easing: "linear" }),
      ctx.flyNexus({ duration: 220, easing: SNAP }),
      wipe(items, { delay: 120 }),
      decodeTitle(next),
    ]);
    scan.remove();
    next.classList.remove("ins-cover");
  },

  async mode(ctx, mode) {
    const label = { standby: "Standby", listening: "Listening", thinking: "Thinking", researching: "Searching the web", speaking: "Replying" }[mode];
    await Promise.all([...ctx.io.querySelectorAll("[data-status-text]")].map(e => decode(e, label, 220)));
  },

  async surface(ctx, el, open, kind, scrim) {
    const items = [...el.querySelectorAll("[data-item]")];
    if (kind === "panel") {
      if (open) {
        anim(scrim, [{ opacity: 0 }, { opacity: 1 }], { duration: 120, easing: "linear" });
        await Promise.all([
          anim(el, [{ clipPath: "inset(0 100% 0 0)" }, { clipPath: "inset(0 0 0 0)" }], { duration: 200, easing: SNAP }),
          wipe(items, { delay: 90 }), decodeTitle(el),
        ]);
      } else {
        anim(scrim, [{ opacity: 1 }, { opacity: 0 }], { duration: 120, easing: "linear" });
        await anim(el, [{ clipPath: "inset(0 0 0 0)" }, { clipPath: "inset(0 100% 0 0)" }], { duration: 140, easing: ease.in });
      }
      return;
    }
    // CRT: a bright line first, then the plane opens vertically
    if (open) {
      anim(scrim, [{ opacity: 0 }, { opacity: 1 }], { duration: 120 });
      await Promise.all([
        anim(el, [{ transform: "scale(0, .006)", filter: "brightness(3)" }, { transform: "scale(1, .006)", filter: "brightness(3)", offset: .45 },
                  { transform: "scale(1, 1)", filter: "brightness(1)" }], { duration: 300, easing: SNAP }),
        wipe(items, { delay: 220 }), decodeTitle(el),
      ]);
    } else {
      anim(scrim, [{ opacity: 1 }, { opacity: 0 }], { duration: 140 });
      await anim(el, [{ transform: "scale(1, 1)" }, { transform: "scale(1, .006)", offset: .55 }, { transform: "scale(0, .006)" }],
        { duration: 180, easing: "linear" });
    }
  },

  list(ctx, items) { return wipe(items); },
};

function decodeTitle(scope) {
  const t = scope.querySelector("[data-title]");
  if (!t || t.children.length) return Promise.resolve();   // keep rich titles intact
  return decode(t, t.textContent, 240);
}
