// Theme: Depth (cinematic). The window is a camera moving through layers:
// going deeper flies through the old view into the new one; going back
// pulls out. Surfaces push the world back; a light pointer parallax gives
// the home screen depth. Fakes depth-of-field with scale + brightness +
// opacity: no animated blur over Nexus (the iGPU's most expensive effect).
import { anim, stagger, ease, tiers, kit } from "./kit.js";

const ORDER = ["home", "convo", "library", "memory"];
const IN = ease.expoOut;

let parallaxOff = null;
function parallax(ctx) {
  parallaxOff?.();
  const io = ctx.io;
  let raf = 0, px = 0, py = 0;
  const move = e => {
    const r = io.getBoundingClientRect();
    px = (e.clientX - r.left) / r.width - .5; py = (e.clientY - r.top) / r.height - .5;
    if (!raf) raf = requestAnimationFrame(apply);
  };
  const apply = () => {
    raf = 0;
    if (kit.reduced || ctx.view !== "home" || io.dataset.theme !== "depth") { io.style.removeProperty("--px"); io.style.removeProperty("--py"); return; }
    io.style.setProperty("--px", px.toFixed(3)); io.style.setProperty("--py", py.toFixed(3));
  };
  io.addEventListener("pointermove", move);
  parallaxOff = () => { io.removeEventListener("pointermove", move); io.style.removeProperty("--px"); io.style.removeProperty("--py"); };
}

export default {
  id: "depth",
  name: "Depth",
  line: "Cinematic. A camera moving through layers: fly through the old view, push the world back for panels.",
  thinking: "<i></i><i></i><i></i>",
  spec: [
    ["Enter", "520 ms expo-out from scale .9 (deeper) or 1.08 (back)"],
    ["Exit", "300 ms emphasized-accelerate to scale 1.1 and transparent: the camera passes through"],
    ["View", "direction-aware: home → conversation → library → memory is forward"],
    ["State", "listening and thinking pull focus: the world recedes (scale .97, dims) and Nexus stays sharp; sonar rings while researching"],
    ["Panel", "world pushes back to .94 and dims; panel swings in with a 10° Y-rotation"],
    ["List", "cards settle from the camera (scale 1.08 → 1), 45 ms stagger"],
    ["Extras", "pointer parallax on home (three planes, ±8 px)"],
    ["Reduced", "crossfades only, no scale or parallax, no recede"],
  ],
  init: parallax,

  async view(ctx, to) {
    const fwd = ORDER.indexOf(to) > ORDER.indexOf(ctx.view);
    const { from, to: next } = ctx.swap(to, { keep: true });
    const { t1, t2, t3, t4 } = tiers(next);
    const layers = [t1, [...t2, ...t3], t4];
    await Promise.all([
      anim(from, [{ transform: "none", opacity: 1 }, { transform: `scale(${fwd ? 1.1 : .92})`, opacity: 0 }],
        { duration: 300, easing: ease.emphIn }),
      ctx.flyNexus({ duration: 620, easing: ease.inOut, delay: 60 }),
      // each depth plane arrives on its own beat: far planes first
      ...layers.map((els, i) => stagger(els,
        [{ transform: `scale(${fwd ? .9 - i * .02 : 1.08 + i * .03})`, opacity: 0 }, { transform: "none", opacity: 1 }],
        { duration: 520, easing: IN, delay: 150 + i * 70, step: 0 })),
    ]);
  },

  async mode() { /* all state reaction is CSS: see depth.css */ },

  // The world pushing back is CSS (.io[data-surface] in depth.css), so it
  // holds while the surface is open; JS only moves the surface itself.
  async surface(ctx, el, open, kind, scrim) {
    const items = [...el.querySelectorAll("[data-item]")];
    const inFrom = kind === "panel" ? "perspective(900px) translateX(-60px) rotateY(10deg)" : "scale(.9) translateY(18px)";
    el.style.transformOrigin = kind === "panel" ? "0 50%" : "50% 50%";
    if (open) {
      await Promise.all([
        anim(scrim, [{ opacity: 0 }, { opacity: 1 }], { duration: 400 }),
        anim(el, [{ transform: inFrom, opacity: 0 }, { transform: "none", opacity: 1 }], { duration: 520, easing: IN, delay: 40 }),
        stagger(items, [{ transform: "scale(1.06)", opacity: 0 }, { transform: "none", opacity: 1 }], { duration: 420, easing: IN, step: 40, delay: 160 }),
      ]);
    } else {
      await Promise.all([
        anim(scrim, [{ opacity: 1 }, { opacity: 0 }], { duration: 300 }),
        anim(el, [{ transform: "none", opacity: 1 }, { transform: inFrom, opacity: 0 }], { duration: 260, easing: ease.emphIn }),
      ]);
      await new Promise(r => setTimeout(r, 160 * kit.speed));   // let the world settle forward
    }
  },

  list(ctx, items) {
    return stagger(items, [{ transform: "scale(1.08) translateY(-6px)", opacity: 0 }, { transform: "none", opacity: 1 }],
      { duration: 480, easing: IN, step: 45 });
  },
};
