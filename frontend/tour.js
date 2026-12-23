// First-run walkthrough: a spotlight on one part of IO with a short caption,
// Next / Back / Skip. Fixed copy, no model calls (deterministic first).
// Seen-ness lives server-side in ui.json (GET/PUT /ui/prefs): pywebview
// discards localStorage between launches. Settings → Replay walkthrough
// starts it again.
import { anim, ease, reduced } from "./motion.js";

// `target` is a selector or a list tried in order (first one on screen wins);
// null centres the caption. `panel` opens the Account panel on that tab.
export const STEPS = [
  { id: "welcome", title: "Welcome to IO",
    body: "IO is an assistant that runs on this computer, and what it remembers stays here. Here’s a quick look around.",
    target: null },
  { id: "talk", title: "Talk or type",
    body: "Type here, or press the mic and just talk. Alt+Space starts listening too.",
    target: ".askbar" },
  { id: "memory", title: "Tell IO things, ask later",
    body: "Mention things as they come up, like “Sara’s birthday is 12 May”, then ask about them any time. Everything IO remembers is under Memory.",
    target: '[data-nav="records"]' },
  { id: "tasks", title: "Tasks",
    body: "Say “remind me to call the bank on Friday” and IO adds a task. Open tasks show here on your home screen.",
    target: [".standby-widgets .w-todo", ".standby-widgets"] },
  { id: "web", title: "Web answers",
    body: "Ask about the outside world, like news or a quick fact, and IO searches the web and shows its sources. Turn on Web answers in IO configuration.",
    target: ".askbar" },
  { id: "import", title: "Bring your history",
    body: "Used ChatGPT, Claude or Gemini? Drop their data export here. It’s read on this computer, and you check everything before it’s saved.",
    target: [".settings-import", "#settings"], panel: "import" },
  { id: "settings", title: "Settings",
    body: "Voice, sync, updates and the folders IO can read are all here. You can replay this walkthrough from here too.",
    target: "#settings", panel: "settings" },
  { id: "phone", title: "Pair your phone",
    body: "IO has an Android app. Show the pairing QR here and scan it from the phone app, and your phone can reach this computer.",
    target: ['[data-tour="pair"]', "#settings"], panel: "settings" },
];

// ── pure helpers (tested under node) ─────────────────────────────────────
// Unknown prefs (offline, older server) never start the tour.
export const shouldStart = (prefs) => !!prefs && prefs.tour_seen === false;

const clamp = (v, lo, hi) => Math.max(lo, Math.min(v, hi));

// Where the caption card goes: below the target, else above, else beside it
// (left, then right), else centred. Always inside the window.
export function placeCaption(t, card, vp, gap = 14, margin = 16) {
  const centre = { side: "center",
    left: Math.round((vp.width - card.width) / 2), top: Math.round((vp.height - card.height) / 2) };
  if (!t) return centre;
  const x = clamp(t.left + t.width / 2 - card.width / 2, margin, vp.width - margin - card.width);
  const y = clamp(t.top + t.height / 2 - card.height / 2, margin, vp.height - margin - card.height);
  if (t.top + t.height + gap + card.height <= vp.height - margin)
    return { side: "below", left: x, top: t.top + t.height + gap };
  if (t.top - gap - card.height >= margin)
    return { side: "above", left: x, top: t.top - gap - card.height };
  if (t.left - gap - card.width >= margin)
    return { side: "left", left: t.left - gap - card.width, top: y };
  if (t.left + t.width + gap + card.width <= vp.width - margin)
    return { side: "right", left: t.left + t.width + gap, top: y };
  return centre;
}

// ── DOM ──────────────────────────────────────────────────────────────────
function resolve(target) {
  for (const sel of [].concat(target || [])) {
    const el = document.querySelector(sel);
    if (!el) continue;
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0) return r;
  }
  return null;
}

let active = null;

export function startTour(ctx, { onEnd } = {}) {
  if (active) return active;
  const returnFocus = document.activeElement;
  let i = 0;
  let raf = 0;
  let openedPanel = false;
  let last = "";

  const root = document.createElement("div");
  root.className = "tour";
  root.setAttribute("role", "dialog");
  root.setAttribute("aria-modal", "true");
  root.setAttribute("aria-labelledby", "tour-title");
  root.innerHTML = `
    <div class="tour-spot"></div>
    <div class="tour-card">
      <div class="tour-count" aria-hidden="true"></div>
      <h3 class="tour-title" id="tour-title"></h3>
      <p class="tour-body" aria-live="polite"></p>
      <div class="tour-actions">
        <button type="button" class="tour-skip">Skip</button>
        <button type="button" class="tour-back">Back</button>
        <button type="button" class="tour-next">Next</button>
      </div>
    </div>`;
  if (reduced()) root.classList.add("still");
  document.body.appendChild(root);
  const spot = root.querySelector(".tour-spot");
  const card = root.querySelector(".tour-card");
  const nextBtn = root.querySelector(".tour-next");
  const backBtn = root.querySelector(".tour-back");

  const panelOpen = () => {
    const s = document.getElementById("settings");
    return !!s && !s.hidden;
  };

  function show(n) {
    i = clamp(n, 0, STEPS.length - 1);
    const step = STEPS[i];
    if (step.panel) {
      if (!panelOpen()) openedPanel = true;
      ctx.showSettingsTab && ctx.showSettingsTab(step.panel);
    } else if (panelOpen()) {
      ctx.closeSettings && ctx.closeSettings();
    }
    // the Account panel scrolls: bring the target into view
    for (const sel of [].concat(step.target || [])) {
      const el = document.querySelector(sel);
      if (el && el.scrollIntoView) { el.scrollIntoView({ block: "center" }); break; }
    }
    root.dataset.step = step.id;
    root.querySelector(".tour-count").textContent = `${i + 1} of ${STEPS.length}`;
    root.querySelector(".tour-title").textContent = step.title;
    root.querySelector(".tour-body").textContent = step.body;
    backBtn.disabled = i === 0;
    nextBtn.textContent = i === STEPS.length - 1 ? "Done" : "Next";
    nextBtn.focus();
    anim(card, [{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }],
      { duration: 240, easing: ease.out });
  }

  // Follows its target every frame: views mount, panels slide, windows resize.
  function frame() {
    const r = resolve(STEPS[i].target);
    const vp = { width: window.innerWidth, height: window.innerHeight };
    const pad = 8;
    const s = r
      ? { left: r.left - pad, top: r.top - pad, width: r.width + pad * 2, height: r.height + pad * 2 }
      : { left: vp.width / 2, top: vp.height / 2, width: 0, height: 0 };
    const p = placeCaption(r ? s : null, { width: card.offsetWidth, height: card.offsetHeight }, vp);
    const key = `${s.left},${s.top},${s.width},${s.height},${p.left},${p.top}`;
    if (key !== last) {
      last = key;
      Object.assign(spot.style, { left: `${s.left}px`, top: `${s.top}px`,
        width: `${s.width}px`, height: `${s.height}px` });
      root.classList.toggle("blank", !r);   // a 0×0 spot paints no shadow
      Object.assign(card.style, { left: `${p.left}px`, top: `${p.top}px` });
      card.dataset.side = p.side;
    }
    raf = requestAnimationFrame(frame);
  }

  function onKey(e) {
    if (e.key === "Tab") {                 // keep focus on the card
      const bs = [...card.querySelectorAll("button:not(:disabled)")];
      const k = bs.indexOf(document.activeElement);
      e.preventDefault();
      bs[(k + (e.shiftKey ? -1 : 1) + bs.length) % bs.length].focus();
    } else if (e.key === "Escape") { e.preventDefault(); end(); }
    else if (e.key === "ArrowRight") { e.preventDefault(); next(); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); show(i - 1); }
    e.stopPropagation();                   // the app underneath gets no keys
  }

  function next() { i === STEPS.length - 1 ? end() : show(i + 1); }

  function end() {
    if (active !== api) return;
    active = null;
    cancelAnimationFrame(raf);
    window.removeEventListener("keydown", onKey, true);
    ctx.api.saveUiPrefs({ tour_seen: true }).catch(() => { /* asks again next launch */ });
    if (openedPanel && panelOpen()) ctx.closeSettings && ctx.closeSettings();
    anim(root, [{ opacity: 1 }, { opacity: 0 }], { duration: 180, easing: ease.in })
      .then(() => root.remove());
    if (returnFocus && returnFocus.focus && document.contains(returnFocus)) returnFocus.focus();
    onEnd && onEnd();
  }

  nextBtn.onclick = next;
  backBtn.onclick = () => show(i - 1);
  root.querySelector(".tour-skip").onclick = end;
  window.addEventListener("keydown", onKey, true);

  const api = { end, show: (n) => show(n), get step() { return STEPS[i].id; } };
  active = api;
  anim(root, [{ opacity: 0 }, { opacity: 1 }], { duration: 260, easing: ease.out });
  show(0);
  frame();
  return api;
}

export const tourActive = () => active;
