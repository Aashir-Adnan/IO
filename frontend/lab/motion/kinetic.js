// Theme: Kinetic (type-led). Unbounded is a variable font (wght 200–900),
// so motion lives in the letters: titles cascade in with a weight fall, the
// status word waves while IO thinks and swells with your voice while it
// listens, the clock's weight follows the state. Layout moves stay modest
// (rise from 22 px). Cost: animating weight re-lays out that text each frame,
// so it is used only on short labels and titles, never on paragraphs.
import { anim, stagger, ease, tiers, kit } from "./kit.js";

const OUT = ease.expoOut;

// Split an element's text into per-letter spans (returns them). Restored by
// unsplit() so other themes always see plain text.
function split(el) {
  const text = el.textContent;
  el.dataset.kText = text;
  el.innerHTML = [...text].map((c, i) => `<b class="k-l" style="--i:${i}">${c === " " ? "&nbsp;" : c}</b>`).join("");
  return [...el.children];
}
function unsplit(el) { if (el.dataset.kText != null) { el.textContent = el.dataset.kText; delete el.dataset.kText; } }

// WAAPI can't interpolate var(); resolve the element's own weight first.
function weightOf(el) { return getComputedStyle(el).fontWeight || 400; }
function cascadeTitle(scope, delay) {
  const t = scope.querySelector("[data-title]") || scope.querySelector(".home-clock .t");
  if (!t || t.children.length) return Promise.resolve();
  const w = weightOf(t);
  if (kit.reduced) return Promise.resolve();
  const letters = split(t);
  return stagger(letters, [
    { transform: "translateY(.55em)", opacity: 0, fontVariationSettings: `"wght" 820` },
    { transform: "none", opacity: 1, fontVariationSettings: `"wght" ${w}` },
  ], { duration: 480, easing: OUT, step: 14, cap: 24, delay }).then(() => unsplit(t));
}

const rise = (els, o = {}) => stagger(els, [{ transform: "translateY(22px)", opacity: 0 }, { transform: "none", opacity: 1 }],
  { duration: 460, easing: OUT, step: 30, ...o });

export default {
  id: "kinetic",
  name: "Kinetic type",
  line: "Type-led. The letters move: titles cascade in, the status word waves while IO thinks and swells with your voice.",
  thinking: [..."thinking"].map((c, i) => `<b style="--i:${i}">${c}</b>`).join(""),
  spec: [
    ["Easing", "expo-out cubic-bezier(.16,1,.3,1); weight 820 → rest on letters"],
    ["View", "old rows lift out (200 ms); Nexus flies over the empty screen (480 ms); new rows rise 22 px as it lands, by tier; the title cascades letter by letter, 14 ms apart. Nexus never crosses text"],
    ["State", "status word re-cascades; waves (weight 300 ↔ 800) while thinking or searching; weight follows voice level while listening; clock weight 200 / 300 / 500 by state"],
    ["Panel", "slides in 360 ms; heading cascades; rows rise"],
    ["List", "rows rise 22 px, 30 ms stagger"],
    ["Cost", "weight animation re-lays out the label each frame: short labels only"],
    ["Reduced", "no letter motion; weights change instantly; 150 ms fades"],
  ],

  // Nexus never crosses text: old rows lift out first, Nexus flies over an
  // empty screen, and the new rows rise only once it has landed.
  async view(ctx, to) {
    const from = ctx.viewEl(ctx.view);
    await stagger(tiers(from).all, [{ transform: "none", opacity: 1 }, { transform: "translateY(-14px)", opacity: 0 }],
      { duration: 200, easing: ease.emphIn, step: 15, cap: 6 });
    ctx.swap(to);
    const next = ctx.viewEl(to);
    const { t1, t2, t3, t4 } = tiers(next);
    const LAND = 330;   // Nexus is fully home (expo-out, 480 ms) before any text appears
    await Promise.all([
      ctx.flyNexus({ duration: 480, easing: OUT }),
      rise(t1, { delay: LAND, step: 0 }), rise(t2, { delay: LAND + 50, step: 0 }),
      rise(t3, { delay: LAND + 100, step: 0 }), rise(t4, { delay: LAND + 130, step: 30 }),
      cascadeTitle(next, LAND + 60),
    ]);
  },

  async mode(ctx, mode) {
    const labels = [...ctx.io.querySelectorAll("[data-status-text]")];
    if (kit.reduced) return;
    await Promise.all(labels.map(l => {
      const letters = split(l);
      if (mode === "thinking" || mode === "researching") l.classList.add("k-wave"); else l.classList.remove("k-wave");
      return stagger(letters, [{ transform: "translateY(.5em)", opacity: 0 }, { transform: "none", opacity: 1 }],
        { duration: 420, easing: OUT, step: 26, cap: 20 });
      // letters stay split: the wave and the voice weight drive them (CSS)
    }));
  },

  async surface(ctx, el, open, kind, scrim) {
    const items = [...el.querySelectorAll("[data-item]")];
    const off = kind === "panel" ? "translateX(-100%)" : "translateY(26px)";
    if (open) {
      anim(scrim, [{ opacity: 0 }, { opacity: 1 }], { duration: 300 });
      await Promise.all([
        anim(el, [{ transform: off, opacity: kind === "panel" ? 1 : 0 }, { transform: "none", opacity: 1 }], { duration: 380, easing: OUT }),
        cascadeTitle(el, 100), rise(items, { delay: 120 }),
      ]);
    } else {
      anim(scrim, [{ opacity: 1 }, { opacity: 0 }], { duration: 240 });
      await anim(el, [{ transform: "none", opacity: 1 }, { transform: off, opacity: kind === "panel" ? 1 : 0 }], { duration: 240, easing: ease.emphIn });
    }
  },

  list(ctx, items) { return rise(items); },
};
