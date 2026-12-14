// Theme: Orbit (gravitational). Nexus is the centre of mass: content is
// pulled into it on exit and flung out of it on entry, with spring settle.
// Orbit rings (in the disk's own plane) carry the state around Nexus.
import { anim, stagger, spring, ease, tiers, vectorTo, kit } from "./kit.js";

const pull = spring({ stiffness: 210, damping: 21 });   // enter: ~650 ms, ~4% overshoot
const swing = spring({ stiffness: 260, damping: 24 });  // panels

// Pull every element toward Nexus (detail first, structure last).
function implode(view, nexus) {
  const { t1, t2, t3, t4 } = tiers(view);
  const order = [...t4, ...t3, ...t2, ...t1];
  return stagger(order, el => {
    const v = vectorTo(el, nexus);
    return [{ transform: "none", opacity: 1 },
            { transform: `translate(${v.x * .55}px, ${v.y * .55}px) scale(.55)`, opacity: 0 }];
  }, { duration: 220, easing: ease.emphIn, step: 18, cap: 6 });
}

// Fling elements out of Nexus to their place, by tier.
function explode(els, nexus, { step = 55, delay = 0, k = .5 } = {}) {
  return stagger(els, el => {
    const v = vectorTo(el, nexus);
    return [{ transform: `translate(${v.x * k}px, ${v.y * k}px) scale(.7)` }, { transform: "none" }];
  }, { duration: pull.duration, easing: pull.easing, step, delay });
}
function fadeIn(els, { step = 55, delay = 0 } = {}) {
  return stagger(els, [{ opacity: 0 }, { opacity: 1 }], { duration: 260, easing: ease.out, step, delay });
}

export default {
  id: "orbit",
  name: "Orbit",
  line: "Gravitational. Content is pulled into Nexus and flung back out; orbits carry the state.",
  thinking: "<i></i><i></i><i></i>",
  spec: [
    ["Enter", `spring k210 c21 (${pull.duration} ms, ~4% overshoot), transform only`],
    ["Exit", "220 ms emphasized-accelerate, pulled 55% toward Nexus"],
    ["View", "implode → Nexus arcs to its new slot (520 ms) → explode by tier, 55 ms apart"],
    ["State", "orbit rings in the disk plane: speed and count per state; shockwave on change"],
    ["Panel", "swings in on an arc around a far pivot (spring k260)"],
    ["List", "items flung out of Nexus, 35 ms stagger"],
    ["Reduced", "150 ms crossfades, rings still, Nexus still"],
  ],

  async view(ctx, to) {
    const from = ctx.viewEl(ctx.view);
    await implode(from, ctx.nexus);
    ctx.swap(to);
    const next = ctx.viewEl(to);
    const { t1, t2, t3, t4 } = tiers(next);
    const els = [...t1, ...t2, ...t3, ...t4];
    els.forEach(e => { e.style.opacity = 0; });
    // Nexus travels on an arc: a midpoint lifted off the straight line.
    const fly = ctx.flyNexus({
      duration: 520, easing: ease.inOut,
      path: (a, b, A, B) => {
        const lift = Math.min(90, Math.abs(A.x - B.x) * .18);
        return [{ transform: a }, { transform: mid(a, b, lift), offset: .5 }, { transform: b }];
      },
    });
    await new Promise(r => setTimeout(r, 240 * kit.speed));
    els.forEach(e => { e.style.opacity = ""; });
    await Promise.all([fly, explode(els, ctx.nexus), fadeIn(els)]);
  },

  async mode(ctx, mode) {
    // one-shot shockwave ring from Nexus on every state change
    if (ctx.reduced || ctx.nexus.dataset.size !== "lg") return;
    const w = document.createElement("i");
    w.className = "orbit-wave";
    ctx.nexus.querySelector(".aura").append(w);
    await anim(w, [{ transform: "translate(-50%,-50%) scale(.4)", opacity: .9 },
                   { transform: "translate(-50%,-50%) scale(1.6)", opacity: 0 }], { duration: 700, easing: ease.out });
    w.remove();
  },

  async surface(ctx, el, open, kind, scrim) {
    const items = [...el.querySelectorAll("[data-item]")];
    if (kind === "panel") {
      el.style.transformOrigin = "-60% 160%";
      if (open) {
        anim(scrim, [{ opacity: 0 }, { opacity: 1 }], { duration: 240, easing: ease.out });
        await Promise.all([
          anim(el, [{ transform: "rotate(-14deg) translateX(-30px)", opacity: 0 }, { transform: "none", opacity: 1 }],
            { duration: swing.duration, easing: swing.easing }),
          stagger(items, [{ transform: "translateX(-24px)", opacity: 0 }, { transform: "none", opacity: 1 }],
            { duration: 380, easing: ease.emphOut, step: 30, delay: 90 }),
        ]);
      } else {
        anim(scrim, [{ opacity: 1 }, { opacity: 0 }], { duration: 220 });
        await anim(el, [{ transform: "none", opacity: 1 }, { transform: "rotate(-10deg) translateX(-20px)", opacity: 0 }],
          { duration: 220, easing: ease.emphIn });
      }
      return;
    }
    // modal: emerges from Nexus, falls back into it
    const v = vectorTo(el, ctx.nexus);
    const away = `translate(${v.x}px, ${v.y}px) scale(.15)`;
    if (open) {
      anim(scrim, [{ opacity: 0 }, { opacity: 1 }], { duration: 240 });
      await Promise.all([
        anim(el, [{ transform: away, opacity: 0 }, { transform: "none", opacity: 1 }],
          { duration: pull.duration, easing: pull.easing }),
        stagger(items, [{ opacity: 0 }, { opacity: 1 }], { duration: 200, step: 30, delay: 160 }),
      ]);
    } else {
      anim(scrim, [{ opacity: 1 }, { opacity: 0 }], { duration: 240 });
      await anim(el, [{ transform: "none", opacity: 1 }, { transform: away, opacity: 0 }], { duration: 260, easing: ease.emphIn });
    }
  },

  list(ctx, items) {
    return Promise.all([explode(items, ctx.nexus, { step: 35, k: .35 }), fadeIn(items, { step: 35 })]);
  },
};

// Midpoint transform between two "translate(x, y) scale(s)" strings, lifted.
function mid(a, b, lift) {
  const p = s => s.match(/-?[\d.]+/g).map(Number);
  const [ax, ay, as] = p(a), [bx, by, bs] = p(b);
  return `translate(${(ax + bx) / 2}px, ${(ay + by) / 2 - lift}px) scale(${(as + bs) / 2})`;
}
