// Theme: Breath (ambient). Almost nothing moves through space: views
// dissolve into each other, a glow behind Nexus breathes at a rate set by the
// state, and the rest of the screen dims to let Nexus speak. Long, sine-like
// curves. It is close to its own reduced-motion version by design.
import { anim, stagger, ease } from "./kit.js";

const SINE = ease.sine;

export default {
  id: "breath",
  name: "Breath",
  line: "Ambient. Slow dissolves and a glow that breathes with the state; the calmest of the six.",
  thinking: "<i></i>",
  spec: [
    ["Easing", "sine in-out, cubic-bezier(.37,0,.63,1)"],
    ["View", "overlapping dissolve: old out 420 ms, new in 700 ms from +180 ms; Nexus glides 900 ms"],
    ["State", "glow breathes: standby 6 s, thinking 2.8 s, researching 2 s, speaking 3.6 s; listening follows the voice; colour crossfades over 1.2 s"],
    ["Surround", "widgets and clock dim to 50% while IO is busy"],
    ["Panel", "fade + 12 px drift, 420 ms; scrim 600 ms"],
    ["List", "opacity only, 600 ms, 80 ms apart (first 6)"],
    ["Reduced", "same dissolves at 150 ms, glow still"],
  ],

  async view(ctx, to) {
    const { from, to: next } = ctx.swap(to, { keep: true });
    await Promise.all([
      anim(from, [{ opacity: 1 }, { opacity: 0 }], { duration: 420, easing: SINE }),
      anim(next, [{ opacity: 0 }, { opacity: 1 }], { duration: 700, easing: SINE, delay: 180 }),
      ctx.flyNexus({ duration: 900, easing: SINE }),
    ]);
  },

  async mode() { /* CSS: breath.css */ },

  async surface(ctx, el, open, kind, scrim) {
    const dy = kind === "panel" ? "translateX(-12px)" : "translateY(8px)";
    if (open) {
      await Promise.all([
        anim(scrim, [{ opacity: 0 }, { opacity: 1 }], { duration: 600, easing: SINE }),
        anim(el, [{ opacity: 0, transform: dy }, { opacity: 1, transform: "none" }], { duration: 420, easing: SINE }),
      ]);
    } else {
      await Promise.all([
        anim(scrim, [{ opacity: 1 }, { opacity: 0 }], { duration: 420, easing: SINE }),
        anim(el, [{ opacity: 1, transform: "none" }, { opacity: 0, transform: dy }], { duration: 320, easing: SINE }),
      ]);
    }
  },

  list(ctx, items) {
    return stagger(items, [{ opacity: 0 }, { opacity: 1 }], { duration: 600, easing: SINE, step: 80, cap: 6 });
  },
};
