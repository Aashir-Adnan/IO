// Theme: Liquid (morph). Built on the View Transitions API (Chromium 111+;
// IO's Qt WebEngine is Chromium 140). Shared elements melt into each other:
// Nexus flies home ⇄ header, the ask bar becomes the composer, titles morph,
// the Account button grows into the panel, the To-do widget into Tasks.
// Group morphs ride a precomputed spring; one small SVG goo filter on the
// thinking dots. Reduced motion skips the API and crossfades via kit.
import { anim, stagger, spring, ease, kit } from "./kit.js";

const morph = spring({ stiffness: 190, damping: 20 });  // ~700 ms, gentle overshoot
const canVT = () => !!document.startViewTransition && !kit.reduced;

// Shared names live in CSS (liquid.css) while this theme is active; here we
// only set the spring as custom properties that the ::view-transition-*
// pseudo-elements inherit from :root.
function init() {
  const r = document.documentElement.style;
  r.setProperty("--lq-spring", morph.easing);
  r.setProperty("--lq-dur", `${morph.duration}ms`);
  if (!document.getElementById("lq-goo")) {
    document.body.insertAdjacentHTML("beforeend",
      `<svg id="lq-goo" width="0" height="0" style="position:absolute" aria-hidden="true"><filter id="goo">
        <feGaussianBlur in="SourceGraphic" stdDeviation="2.6" result="b"/>
        <feColorMatrix in="b" values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 20 -8"/></filter></svg>`);
  }
}

async function vt(update, types = []) {
  init();
  const t = document.startViewTransition({ update, types });
  // slow-mo (lab): the ::view-transition-* animations are CSS, so scale them here
  if (kit.speed !== 1) t.ready.then(() => document.getAnimations()
    .filter(a => a.effect?.pseudoElement?.startsWith("::view-transition"))
    .forEach(a => { a.playbackRate = 1 / kit.speed; })).catch(() => {});
  await t.finished.catch(() => {});
}

const drip = (items, delay = 0) => stagger(items,
  [{ transform: "translateY(-10px) scaleY(.6)", opacity: 0 }, { transform: "none", opacity: 1 }],
  { duration: morph.duration, easing: morph.easing, step: 40, delay });

export default {
  id: "liquid",
  name: "Liquid",
  line: "Morph. Shared elements melt into each other through the View Transitions API.",
  thinking: "<i></i><i></i><i></i>",
  spec: [
    ["Engine", "View Transitions API, Chromium 140 (named: nexus, ask, title, rail, views, surface)"],
    ["Morph", `spring k190 c20 (${morph.duration} ms) on every shared element`],
    ["View", "Nexus and the ask bar fly to their new homes; the rest crossfades with a 1.5% swell"],
    ["State", "the status pill reshapes to the new word; a slow plasma blob behind Nexus changes hue"],
    ["Panel", "the Account button grows into the panel; the To-do widget into Tasks"],
    ["List", "items drip in from the top edge, 40 ms stagger"],
    ["Reduced", "no View Transition: 150 ms crossfades, blob still"],
  ],
  init,

  async view(ctx, to) {
    if (!canVT()) {
      ctx.swap(to, { keep: true });
      ctx.placeNexus();
      await Promise.all([anim(ctx.viewEl(to), [{ opacity: 0 }, { opacity: 1 }], 150), anim(document.querySelector(".leaving-old"), [{ opacity: 1 }, { opacity: 0 }], 150)]);
      return;
    }
    await vt(() => { ctx.swap(to); ctx.placeNexus(); }, ["view"]);
  },

  // Owns the DOM update so the status pill can morph from old word to new.
  ownsModeApply: true,
  async mode(ctx, mode, prev, apply) {
    if (!canVT()) { apply(); return; }
    await vt(apply, ["mode"]);
  },

  async surface(ctx, el, open, kind, scrim) {
    const items = [...el.querySelectorAll("[data-item]")];
    const src = kind === "panel" ? document.getElementById("acct")
      : (ctx.view === "home" ? document.querySelector(".v-home .widget:nth-child(3)") : null);
    if (!canVT() || !src) {
      if (open) {
        anim(scrim, [{ opacity: 0 }, { opacity: 1 }], 200);
        await anim(el, [{ opacity: 0, transform: "scale(.96)" }, { opacity: 1, transform: "none" }], { duration: morph.duration, easing: morph.easing });
      } else {
        anim(scrim, [{ opacity: 1 }, { opacity: 0 }], 200);
        await anim(el, [{ opacity: 1 }, { opacity: 0 }], 180);
      }
      return;
    }
    if (open) {
      // stage already un-hid the surface; hide it again so the "old"
      // snapshot is the closed state, then reveal inside the transition.
      el.hidden = true; scrim.hidden = true;
      src.style.viewTransitionName = "surface";
      await vt(() => {
        src.style.viewTransitionName = "";
        el.style.viewTransitionName = "surface";
        el.hidden = false; scrim.hidden = false;
        drip(items, 120);
      }, ["surface"]);
      el.style.viewTransitionName = "";
    } else {
      el.style.viewTransitionName = "surface";
      await vt(() => {
        el.style.viewTransitionName = "";
        el.hidden = true; scrim.hidden = true;
        src.style.viewTransitionName = "surface";
      }, ["surface"]);
      src.style.viewTransitionName = "";
    }
  },

  list(ctx, items) { return drip(items); },

  toggle(ctx, tg) {
    // the knob stretches like a droplet as it travels
    anim(tg.querySelector("i"), [{ scale: "1 1" }, { scale: "1.55 .85", offset: .4 }, { scale: "1 1" }],
      { duration: 380, easing: ease.out, fill: "none" });
  },
};
