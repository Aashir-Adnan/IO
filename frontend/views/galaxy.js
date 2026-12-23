// Galaxy — everything IO knows as planets (groupings) and moons (members).
// Data: GET /galaxy (grouped in Python). Themes: per planet, editable here or
// by asking IO ("make the family planet warmer"). Renderer: galaxy/renderer.js.
// GPU care, like the Nexus: 60 fps only while dragging/flying, 30 just after
// input, 8 when idle, nothing under reduced motion unless something changed;
// paused when hidden; dynamic resolution when frames run late.
import { icon } from "../vendor/icons.js";
import { roll } from "../fx.js";
import { createRenderer } from "../galaxy/renderer.js";
import {
  PRESETS, layoutPlanets, layoutMembers, memberPosition, perspective, lookAt, mul, project,
  camEye, clampCam, flyStep, framePlanet, overview, pick, search, themeUniforms,
  resolveThisPlanet, targetFps, governor,
} from "../galaxy/math.js";

const esc = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const FOV = 0.85;
const PIXEL_BUDGET = 1.6e6;          // internal render pixels at quality 1
const ETYPES = new Set(["person", "place", "item", "occasion"]);

export function mount(root, ctx) {
  root.innerHTML = `
    <section class="galaxy">
      <canvas class="gx-canvas" aria-label="Galaxy map of your memory"></canvas>
      <div class="gx-labels" aria-hidden="true"></div>
      <div class="gx-tip" hidden></div>
      <header class="gx-head">
        <div class="gx-title"><h1 title="Galaxy" aria-label="Galaxy">${icon("planet", { size: 28 })}</h1><span class="gx-count"></span></div>
        <div class="gx-search">
          ${icon("magnifyingGlass", { size: 15 })}
          <input class="gx-q" placeholder="Find a person, place, memory…" autocomplete="off" spellcheck="false" />
          <div class="gx-results" hidden></div>
        </div>
      </header>
      <aside class="gx-panel" hidden></aside>
      <form class="gx-ask">
        <input class="gx-ask-in" placeholder="Ask IO to restyle a planet — “make this planet warmer”" autocomplete="off" />
        <button type="submit" aria-label="Send">${icon("arrowUp", { size: 15 })}</button>
      </form>
      <div class="gx-toast" hidden></div>
      <div class="gx-empty" hidden>Nothing here yet. Tell IO about your people, places and plans and they'll appear as planets.</div>
    </section>`;

  const $ = (s) => root.querySelector(s);
  const canvas = $(".gx-canvas"), labelsEl = $(".gx-labels"), tipEl = $(".gx-tip");
  const panel = $(".gx-panel"), qEl = $(".gx-q"), resultsEl = $(".gx-results");
  const toast = $(".gx-toast"), countEl = $(".gx-count");
  const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

  const r = createRenderer(canvas);
  if (!r) {
    $(".gx-empty").hidden = false;
    $(".gx-empty").textContent = "This window can't draw 3D (WebGL2 is unavailable).";
    return;
  }

  // --- scene state -----------------------------------------------------------
  let data = { planets: [], edges: [] };
  let layout = [], orbits = [], memberIndex = [], planetOf = new Map(), memberById = new Map(), slotOf = new Map();
  let uniforms = [], targets = [];
  let posBuf = new Float32Array(0);
  const cam = { target: [0, 0, 0], dist: 120, yaw: 0.5, pitch: 0.62, minDist: 3, maxDist: 320 };
  let fly = null;                        // {from, to, t0, ms}
  let selPlanet = null, selMember = null, hover = null;
  let simT = 0, lastFrame = 0, lastInput = performance.now(), dragging = false, dirty = true;
  const gov = { quality: 1, slow: 0, fast: 0 };
  let visible = true;
  let projPlanets = [], projMembers = [];
  const labelEls = new Map();

  // --- data ----------------------------------------------------------------------
  async function load(focusId) {
    try { data = await ctx.api.galaxy(); }
    catch { showToast("Couldn't load the galaxy."); return; }
    const planets = data.planets || [];
    roll(countEl, `${data.total || 0} memories · ${planets.length} planets`);
    $(".gx-empty").hidden = (data.total || 0) > 0;
    layout = layoutPlanets(planets);
    orbits = planets.map((p, i) => layoutMembers(p, layout[i].radius));
    memberIndex = []; planetOf = new Map(); memberById = new Map(); slotOf = new Map();
    planets.forEach((p, pi) => p.members.forEach((m, mi) => {
      memberIndex.push({ pi, mi, id: m.id });
      planetOf.set(m.id, pi); memberById.set(m.id, m); slotOf.set(m.id, mi);
    }));
    posBuf = new Float32Array(memberIndex.length * 3);
    uniforms = planets.map((p) => themeUniforms(p.theme, p.id));
    targets = uniforms.map((u) => ({ ...u }));
    buildLabels();
    pushPlanets(); pushMemberStyle();
    const ov = overview(layout);
    cam.maxDist = ov.dist * 1.6;
    if (!fly) Object.assign(cam, ov);
    const want = focusId || ctx.store.get().galaxyFocus;
    if (want) {
      ctx.store.set({ galaxyFocus: null });
      const pi = planets.findIndex((p) => p.id === want);
      if (pi >= 0) selectPlanet(pi, { instant: true });
    }
    dirty = true;
  }

  function buildLabels() {
    labelsEl.innerHTML = ""; labelEls.clear();
    data.planets.forEach((p, i) => {
      const el = document.createElement("button");
      el.className = "gx-label";
      el.innerHTML = `<b>${esc(p.label)}</b><span>${p.count}</span>`;
      el.onclick = () => selectPlanet(i);
      labelsEl.appendChild(el);
      labelEls.set(p.id, el);
    });
  }

  function pushPlanets() {
    r.setPlanets(layout.map((l, i) => ({
      center: l.center, radius: l.radius, u: uniforms[i],
      highlight: selPlanet === i ? 2 : (hover && hover.kind === "planet" && hover.pi === i ? 1 : 0),
    })));
  }

  function pushMemberStyle() {
    const n = memberIndex.length;
    const attrs = new Float32Array(n * 4), flags = new Float32Array(n);
    memberIndex.forEach((mm, k) => {
      const u = uniforms[mm.pi], o = orbits[mm.pi][mm.mi];
      attrs.set([...u.accent, o.size], k * 4);
      let f = 0;
      if (selPlanet !== null && mm.pi !== selPlanet && !(selMember && related(selMember, mm.id))) f = 1;
      if (hover && hover.kind === "member" && hover.id === mm.id) f = 2;
      if (selMember === mm.id) f = 3;
      flags[k] = f;
    });
    r.setMemberStyle(attrs, flags);
  }

  let edgeSet = new Map();   // member id → set of neighbours
  function related(a, b) { return edgeSet.get(a)?.has(b); }
  function indexEdges() {
    edgeSet = new Map();
    for (const [a, b] of data.edges || []) {
      if (!edgeSet.has(a)) edgeSet.set(a, new Set());
      if (!edgeSet.has(b)) edgeSet.set(b, new Set());
      edgeSet.get(a).add(b); edgeSet.get(b).add(a);
    }
  }
  function activeEdges() {
    const out = [];
    if (selMember) { for (const b of edgeSet.get(selMember) || []) out.push([selMember, b]); }
    else if (selPlanet !== null) {
      for (const [a, b] of data.edges || []) {
        if (planetOf.get(a) === selPlanet || planetOf.get(b) === selPlanet) out.push([a, b]);
        if (out.length > 600) break;
      }
    }
    return out;
  }

  // --- selection ------------------------------------------------------------------
  function outerOrbit(pi) { return Math.max(0, ...orbits[pi].map((o) => o.orbit)); }

  function flyTo(to, ms = 900) {
    if (reduced || ms === 0) { Object.assign(cam, to); clampCam(cam); fly = null; dirty = true; return; }
    fly = { from: { target: [...cam.target], dist: cam.dist, yaw: cam.yaw, pitch: cam.pitch }, to, t0: performance.now(), ms };
    poke();
  }

  function selectPlanet(pi, { instant = false } = {}) {
    selPlanet = pi; selMember = null;
    const l = layout[pi];
    flyTo(framePlanet(l.center, l.radius, outerOrbit(pi), cam), instant ? 0 : 900);
    pushPlanets(); pushMemberStyle(); renderPanel(); syncLevels(); poke();
  }

  function selectMember(id) {
    const pi = planetOf.get(id);
    if (pi === undefined) return;
    if (selPlanet !== pi) {
      selPlanet = pi;
      const l = layout[pi];
      flyTo(framePlanet(l.center, l.radius, outerOrbit(pi), cam));
    }
    selMember = id;
    pushPlanets(); pushMemberStyle(); renderPanel(); syncLevels(); poke();
  }

  // Drill-down = nav levels (nav.js): [planet, member]. Back (button, Esc, Alt+←,
  // mouse back, empty space, double-click, a crumb) is always ctx.back(): it pops
  // the last level and calls its handler, which undoes exactly that level.
  const backToPlanet = () => { selMember = null; pushMemberStyle(); renderPanel(); syncLevels(); poke(); };
  const backToOverview = () => {
    selPlanet = null; selMember = null; pushPlanets(); pushMemberStyle(); renderPanel();
    flyTo(overview(layout)); syncLevels();
  };
  function syncLevels() {
    const lv = [];
    if (selPlanet !== null) lv.push({ id: "planet", label: data.planets[selPlanet].label, back: backToOverview });
    if (selMember) lv.push({ id: "member", label: memberById.get(selMember)?.label || "", back: backToPlanet });
    ctx.nav.setLevels(lv);
  }
  const back = () => (selMember || selPlanet !== null) && ctx.back();

  // --- side panel ------------------------------------------------------------------
  function renderPanel() {
    if (selPlanet === null) { panel.hidden = true; panel.innerHTML = ""; return; }
    panel.hidden = false;
    const p = data.planets[selPlanet];
    if (selMember) return renderMember(p, memberById.get(selMember));
    const t = p.theme;
    panel.innerHTML = `
      <button class="gx-p-back">${icon("arrowLeft", { size: 13 })} All planets</button>
      <div class="gx-p-head">
        <span class="gx-swatch" style="--a:${esc(t.palette.primary)};--b:${esc(t.palette.accent)}"></span>
        <div><h2>${esc(p.label)}</h2><div class="gx-p-sub">${p.count} ${p.count === 1 ? "member" : "members"}${p.count > p.members.length ? ` · showing ${p.members.length}` : ""}</div></div>
      </div>
      <div class="gx-members">${p.members.map((m) => `
        <button class="gx-m" data-id="${esc(m.id)}"><i style="background:${esc(t.palette.accent)}"></i>
          <span class="gx-m-l">${esc(m.label)}</span>${m.sub ? `<span class="gx-m-s">${esc(m.sub)}</span>` : ""}</button>`).join("")
        || `<div class="gx-none">No members yet.</div>`}</div>
      <details class="gx-theme">
        <summary>Look</summary>
        <label>Surface <select data-k="surface">${PRESETS.map((s) => `<option${s === t.surface ? " selected" : ""}>${s}</option>`).join("")}</select></label>
        <label>Main colour <input type="color" data-k="primary" value="${esc(t.palette.primary)}"></label>
        <label>Second tone <input type="color" data-k="secondary" value="${esc(t.palette.secondary)}"></label>
        <label>Moons &amp; highlights <input type="color" data-k="accent" value="${esc(t.palette.accent)}"></label>
        <label>Atmosphere <input type="range" min="0" max="1" step="0.05" data-k="density" value="${t.atmosphere.density}"></label>
        <label>Glow <input type="range" min="0" max="1" step="0.05" data-k="glow" value="${t.glow}"></label>
        <label class="gx-check"><input type="checkbox" data-k="rings"${t.rings.enabled ? " checked" : ""}> Rings</label>
        <button type="button" class="gx-reset">Reset to original</button>
      </details>`;
    panel.querySelector(".gx-p-back").onclick = () => ctx.back();
    panel.querySelectorAll(".gx-m").forEach((b) => { b.onclick = () => selectMember(b.dataset.id); });
    panel.querySelectorAll(".gx-theme [data-k]").forEach((inp) => {
      inp.addEventListener("input", () => editTheme(inp.dataset.k, inp.type === "checkbox" ? inp.checked : inp.value));
    });
    panel.querySelector(".gx-reset").onclick = async () => {
      try { await ctx.api.galaxyReset(p.id); await refreshThemes(p.id); } catch { showToast("Couldn't reset."); }
    };
  }

  async function renderMember(p, m) {
    if (!m) return;
    const head = `<button class="gx-p-back">${icon("arrowLeft", { size: 13 })} ${esc(p.label)}</button>`;
    if (m.etype !== "record" && ETYPES.has(m.etype)) {
      panel.innerHTML = head + `<div class="gx-insp"></div>`;
      panel.querySelector(".gx-p-back").onclick = () => back();
      try {
        const e = await ctx.api.entity(m.etype, m.eid);
        if (selMember !== m.id) return;      // moved on while loading
        panel.querySelector(".gx-insp").innerHTML = `
          <div class="gx-rec-k">${esc(e.subtitle || m.etype)}</div>
          <h2>${esc(e.name)}</h2>
          ${m.sub ? `<p>${esc(m.sub)}</p>` : ""}
          ${(e.facts || []).length ? `<div class="gx-facts">${e.facts.map((f) => `
            <div class="gx-fact"><span>${esc(f.label)}</span>${esc(f.text)}</div>`).join("")}</div>`
            : `<div class="gx-none">No notes linked yet.</div>`}
          ${(edgeSet.get(m.id)?.size) ? `<div class="gx-rel">${[...edgeSet.get(m.id)].map((id) => memberById.get(id))
            .filter(Boolean).map((x) => `<button class="gx-chip" data-id="${esc(x.id)}">${esc(x.label)}</button>`).join("")}</div>` : ""}`;
        panel.querySelectorAll(".gx-chip").forEach((b) => { b.onclick = () => selectMember(b.dataset.id); });
      } catch { panel.querySelector(".gx-insp").innerHTML = `<div class="gx-none">Couldn't open ${esc(m.label)}.</div>`; }
      return;
    }
    const when = m.when ? new Date(m.when).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" }) : "";
    panel.innerHTML = head + `
      <div class="gx-rec">
        <div class="gx-rec-k">${esc([m.sub, when, m.status].filter(Boolean).join(" · "))}</div>
        <h2>${esc(m.label)}</h2>
        ${m.detail ? `<p>${esc(m.detail)}</p>` : ""}
        ${(edgeSet.get(m.id)?.size) ? `<div class="gx-rel">${[...edgeSet.get(m.id)].map((id) => memberById.get(id))
          .filter(Boolean).map((x) => `<button class="gx-chip" data-id="${esc(x.id)}">${esc(x.label)}</button>`).join("")}</div>` : ""}
      </div>`;
    panel.querySelector(".gx-p-back").onclick = () => back();
    panel.querySelectorAll(".gx-chip").forEach((b) => { b.onclick = () => selectMember(b.dataset.id); });
  }

  let saveT = 0;
  function editTheme(k, v) {
    const p = data.planets[selPlanet];
    const t = structuredClone(p.theme);
    if (k === "surface") t.surface = v;
    else if (k === "primary" || k === "secondary" || k === "accent") t.palette[k] = v;
    else if (k === "density") t.atmosphere.density = +v;
    else if (k === "glow") t.glow = +v;
    else if (k === "rings") t.rings.enabled = !!v;
    p.theme = t;
    setTheme(selPlanet, t);
    clearTimeout(saveT);
    saveT = setTimeout(() => ctx.api.galaxyTheme(p.id, t).catch(() => showToast("Couldn't save that look.")), 250);
  }

  function setTheme(pi, theme) {
    const u = themeUniforms(theme, data.planets[pi].id);
    targets[pi] = u;
    // discrete parts switch at once; colours blend in the frame loop
    Object.assign(uniforms[pi], { preset: u.preset, rings: u.rings, ringTilt: u.ringTilt, ringWidth: u.ringWidth });
    if (reduced) uniforms[pi] = { ...u };
    pushPlanets(); pushMemberStyle(); poke();
  }

  async function refreshThemes(focusId) {
    let g;
    try { g = await ctx.api.galaxy(); } catch { return; }
    const byId = new Map((g.planets || []).map((p) => [p.id, p]));
    if ((g.planets || []).length !== data.planets.length || g.planets.some((p, i) => p.id !== data.planets[i].id)) {
      await load(focusId); return;
    }
    data.planets.forEach((p, i) => {
      const np = byId.get(p.id);
      if (np && JSON.stringify(np.theme) !== JSON.stringify(p.theme)) { p.theme = np.theme; setTheme(i, np.theme); }
    });
    if (focusId) {
      const pi = data.planets.findIndex((p) => p.id === focusId);
      if (pi >= 0 && pi !== selPlanet) selectPlanet(pi);
    }
    if (selPlanet !== null && !selMember) renderPanel();
  }

  // --- search -------------------------------------------------------------------------
  let hits = [];
  qEl.addEventListener("input", () => {
    hits = search(data.planets, qEl.value);
    resultsEl.hidden = !hits.length;
    resultsEl.innerHTML = hits.map((h, i) => `<button data-i="${i}"><span>${esc(h.label)}</span><em>${esc(h.kind === "planet" ? "planet" : h.planetLabel)}</em></button>`).join("");
    resultsEl.querySelectorAll("button").forEach((b) => { b.onclick = () => go(hits[+b.dataset.i]); });
  });
  qEl.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && hits[0]) { e.preventDefault(); go(hits[0]); }
  });
  function go(h) {
    resultsEl.hidden = true;
    if (h.kind === "planet") selectPlanet(data.planets.findIndex((p) => p.id === h.id));
    else selectMember(h.id);
  }

  // --- ask IO (a normal chat turn, answered here as a toast) ---------------------------
  const prevTurn = ctx.onTurn, prevProgress = ctx.onProgress;
  let asking = false;
  ctx.onTurn = (frame) => {
    asking = false;
    if (frame.conversation_id) ctx.store.set({ conversationId: frame.conversation_id });
    showToast(frame.text || "Done.", 5200);
  };
  ctx.onProgress = (f) => { if (asking) showToast(f.stage + "…", 0); };
  const prevError = ctx.onTurnError;
  ctx.onTurnError = () => { if (asking) { asking = false; showToast("IO hit an error on that one."); } };
  $(".gx-ask").addEventListener("submit", async (e) => {
    e.preventDefault();
    const inp = $(".gx-ask-in");
    const raw = inp.value.trim();
    if (!raw) return;
    const label = selPlanet !== null ? data.planets[selPlanet].label : null;
    const text = resolveThisPlanet(raw, label);
    inp.value = "";
    asking = true;
    showToast("Working on it…", 0);
    const frame = { text, source: "text", conversation_id: ctx.store.get().conversationId };
    const viaWs = ctx.ws && ctx.ws.send(frame);
    // the shell matches replies to turns in send order (turns.js)
    const turn = ctx.turns ? ctx.turns.sent(frame.conversation_id) : null;
    if (!viaWs) {
      try { ctx.handleTurn({ ...(await ctx.api.sendText({ text, conversationId: frame.conversation_id })), type: "answer" }, turn); }
      catch { ctx.turns && ctx.turns.finish(turn); asking = false; showToast("IO couldn't answer that."); }
    }
  });

  let toastT = 0;
  function showToast(msg, ms = 3200) {
    toast.textContent = msg; toast.hidden = false;
    clearTimeout(toastT);
    if (ms) toastT = setTimeout(() => { toast.hidden = true; }, ms);
  }

  const onTheme = (e) => refreshThemes(e.detail && e.detail.planet);
  window.addEventListener("io:galaxy-theme", onTheme);

  // --- input ----------------------------------------------------------------------------
  let down = null, ptr = null;
  function poke() { lastInput = performance.now(); dirty = true; }
  const at = (e) => { const rc = canvas.getBoundingClientRect(); return { x: e.clientX - rc.left, y: e.clientY - rc.top }; };
  canvas.addEventListener("pointerdown", (e) => {
    canvas.setPointerCapture(e.pointerId);
    ptr = at(e);
    down = { x: e.clientX, y: e.clientY, yaw: cam.yaw, pitch: cam.pitch, target: [...cam.target],
      pan: e.button === 2 || e.shiftKey, moved: false };
    resultsEl.hidden = true;
    poke();
  });
  canvas.addEventListener("pointermove", (e) => {
    ptr = at(e);
    if (down) {
      const dx = e.clientX - down.x, dy = e.clientY - down.y;
      if (Math.hypot(dx, dy) > 4) { down.moved = true; dragging = true; fly = null; }
      if (down.moved) {
        if (down.pan) {
          const k = cam.dist * 0.0016, cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw);
          cam.target = [down.target[0] - dx * cy * k, down.target[1] + dy * k, down.target[2] + dx * sy * k];
        } else {
          cam.yaw = down.yaw - dx * 0.0055;
          cam.pitch = down.pitch + dy * 0.0045;
        }
        clampCam(cam);
      }
    }
    poke();
  });
  canvas.addEventListener("pointerup", (e) => {
    const wasClick = down && !down.moved;
    down = null; dragging = false;
    ptr = at(e);
    if (wasClick && ptr) {
      const h = pick(ptr, projPlanets, projMembers);
      if (!h) back();
      else if (h.kind === "planet") selectPlanet(data.planets.findIndex((p) => p.id === h.id));
      else selectMember(h.id);
    }
    poke();
  });
  canvas.addEventListener("pointerleave", () => { ptr = null; setHover(null); });
  canvas.addEventListener("contextmenu", (e) => e.preventDefault());
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    fly = null;
    cam.dist *= Math.exp(e.deltaY * 0.0012);
    clampCam(cam);
    poke();
  }, { passive: false });
  canvas.addEventListener("dblclick", () => back());

  // Esc: close the search list first; otherwise the shell's Esc = ctx.back()
  const onKey = (e) => {
    if (e.key !== "Escape") return;
    if (!resultsEl.hidden) { resultsEl.hidden = true; e.stopPropagation(); }
  };
  window.addEventListener("keydown", onKey, true);

  function setHover(h) {
    const same = (h && hover && h.kind === hover.kind && h.id === hover.id) || (!h && !hover);
    if (same) return;
    hover = h;
    canvas.style.cursor = h ? "pointer" : "";
    pushPlanets(); pushMemberStyle(); dirty = true;
  }

  // --- frame loop ------------------------------------------------------------------------
  const io = "IntersectionObserver" in window ? new IntersectionObserver(([e]) => { visible = e.isIntersecting; }) : null;
  io?.observe(canvas);
  const ro = new ResizeObserver(() => { dirty = true; });
  ro.observe(canvas);
  let raf = 0;
  const tmp = [0, 0, 0];

  function blendThemes(dt) {
    let moving = false;
    const k = Math.min(1, dt * 3.2);
    uniforms.forEach((u, i) => {
      const t = targets[i];
      for (const key of ["primary", "secondary", "accent", "atmo", "ringColor"]) {
        for (let c = 0; c < 3; c++) {
          const d = t[key][c] - u[key][c];
          if (Math.abs(d) > 0.002) { u[key][c] += d * k; moving = true; } else u[key][c] = t[key][c];
        }
      }
      for (const key of ["glow", "density"]) {
        const d = t[key] - u[key];
        if (Math.abs(d) > 0.002) { u[key] += d * k; moving = true; } else u[key] = t[key];
      }
    });
    if (moving) { pushPlanets(); pushMemberStyle(); }
    return moving;
  }

  function frame(now) {
    raf = requestAnimationFrame(frame);
    if (!visible || document.hidden) { lastFrame = 0; return; }
    const fps = targetFps({ dragging, flying: !!fly, sinceInputMs: now - lastInput, reduced, dirty });
    if (!fps) return;
    if (lastFrame && now - lastFrame < 1000 / fps - 1) return;
    if (lastFrame) governor(gov, now - lastFrame, fps);
    const dt = lastFrame ? Math.min((now - lastFrame) / 1000, 0.1) : 0;
    lastFrame = now;
    dirty = false;
    if (!reduced) simT += dt;
    if (blendThemes(dt || 0.016)) dirty = true;

    if (fly) {
      const t = (now - fly.t0) / fly.ms;
      Object.assign(cam, flyStep(fly.from, fly.to, t));
      if (t >= 1) fly = null;
      clampCam(cam);
    }

    // canvas size: CSS px × DPR, within a pixel budget, × governor quality
    const cssW = canvas.clientWidth, cssH = canvas.clientHeight;
    if (!cssW || !cssH) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const scale = Math.min(dpr, Math.sqrt(PIXEL_BUDGET / (cssW * cssH))) * gov.quality;
    const w = Math.max(2, Math.round(cssW * scale)), h = Math.max(2, Math.round(cssH * scale));
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }

    const eye = camEye(cam);
    const view = lookAt(eye, cam.target);
    const proj = perspective(FOV, cssW / cssH, 0.1, 2000);
    const vp = mul(proj, view);
    const invViewRot = [view[0], view[4], view[8], view[1], view[5], view[9], view[2], view[6], view[10]];

    // members: orbit positions (cheap even for thousands)
    projMembers = [];
    memberIndex.forEach((mm, k) => {
      memberPosition(orbits[mm.pi][mm.mi], layout[mm.pi].center, simT, tmp);
      posBuf[k * 3] = tmp[0]; posBuf[k * 3 + 1] = tmp[1]; posBuf[k * 3 + 2] = tmp[2];
    });
    if (memberIndex.length) r.setMemberPositions(posBuf);

    // picking projections only for what can be picked right now
    const focal = 1 / Math.tan(FOV / 2) * cssH / 2;
    projPlanets = layout.map((l, i) => {
      const p = project(vp, l.center, cssW, cssH);
      return { ...p, id: data.planets[i].id, pi: i, r: p.front ? l.radius * focal / p.depth : 0 };
    });
    memberIndex.forEach((mm, k) => {
      if (selPlanet !== null && mm.pi !== selPlanet) return;
      const p = project(vp, [posBuf[k * 3], posBuf[k * 3 + 1], posBuf[k * 3 + 2]], cssW, cssH);
      if (p.front && p.depth < 140) projMembers.push({ ...p, id: mm.id, planet: data.planets[mm.pi].id });
    });

    const lines = activeEdges();
    if (lines.length) {
      const lp = new Float32Array(lines.length * 6);
      lines.forEach(([a, b], i) => {
        for (const [j, id] of [[0, a], [1, b]]) {
          const pi = planetOf.get(id), mi = slotOf.get(id);
          if (pi === undefined || mi === undefined) continue;   // O(1): no indexOf per edge per frame
          memberPosition(orbits[pi][mi], layout[pi].center, simT, tmp);
          lp.set(tmp, i * 6 + j * 3);
        }
      });
      r.setLines(lp);
    } else r.setLines(new Float32Array(0));

    r.draw({ view, proj, invViewRot, lightV: [view[12], view[13], view[14]], time: simT,
      width: w, height: h, pxScale: w / cssW });

    if (ptr && !dragging) {
      const hh = pick(ptr, projPlanets, projMembers);
      setHover(hh ? (hh.kind === "planet" ? { kind: "planet", id: hh.id, pi: projPlanets.find((p) => p.id === hh.id).pi } : hh) : null);
    }
    placeLabels(projPlanets, cssW, cssH, vp);
  }

  function placeLabels(pp, W, H, vp) {
    pp.forEach((p, i) => {
      const el = labelEls.get(p.id);
      if (!el) return;
      const show = p.front && p.x > -60 && p.x < W + 60 && p.y > -40 && p.y < H + 40 && (selPlanet === null || selPlanet === i || p.r > 6);
      el.style.display = show ? "" : "none";
      if (show) {
        el.style.transform = `translate(${p.x.toFixed(1)}px, ${(p.y + p.r + 8).toFixed(1)}px) translateX(-50%)`;
        el.classList.toggle("on", selPlanet === i);
        el.style.opacity = selPlanet === null || selPlanet === i ? "1" : "0.45";
      }
    });
    const focus = hover && hover.kind === "member" ? hover.id : selMember;
    if (focus && memberById.has(focus)) {
      const pi = planetOf.get(focus), m = memberById.get(focus), mi = slotOf.get(focus);
      const p = project(vp, memberPosition(orbits[pi][mi], layout[pi].center, simT, [0, 0, 0]), W, H);
      tipEl.hidden = !p.front;
      tipEl.innerHTML = `<b>${esc(m.label)}</b>${m.sub ? `<span>${esc(m.sub)}</span>` : ""}`;
      tipEl.style.transform = `translate(${(p.x + 12).toFixed(1)}px, ${(p.y - 10).toFixed(1)}px)`;
    } else tipEl.hidden = true;
  }

  indexEdgesAfterLoad();
  async function indexEdgesAfterLoad() { await load(); indexEdges(); dirty = true; }
  raf = requestAnimationFrame(frame);

  root._cleanup = () => {
    cancelAnimationFrame(raf);
    io?.disconnect(); ro.disconnect();
    window.removeEventListener("keydown", onKey, true);
    window.removeEventListener("io:galaxy-theme", onTheme);
    ctx.onTurn = prevTurn; ctx.onProgress = prevProgress; ctx.onTurnError = prevError;
    clearTimeout(saveT); clearTimeout(toastT);
    r.destroy();
  };
}
