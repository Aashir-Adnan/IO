// Galaxy map — pure maths (no DOM, no WebGL): layout, camera, projection,
// picking, search, theme → shader values. Node-tested (tests/test_frontend_galaxy.py).

export const PRESETS = ["rocky", "gas", "ice", "desert", "ocean", "lava", "crystal", "verdant"];
const GOLDEN = Math.PI * (3 - Math.sqrt(5));

// --- tiny deterministic hash (stable per id across reloads) --------------
export function hash01(str, salt = 0) {
  let h = 2166136261 ^ salt;
  for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
  h ^= h >>> 13; h = Math.imul(h, 0x5bd1e995); h ^= h >>> 15;
  return (h >>> 0) / 4294967296;
}

// --- layout ---------------------------------------------------------------
export function planetRadius(count) {
  return Math.min(3.4, 1.1 + 0.42 * Math.log2(1 + (count || 0)));
}

/** Planets on a flat golden-angle spiral around the core (IO). Deterministic
 *  in the planet order the server sends. */
export function layoutPlanets(planets) {
  return planets.map((p, i) => {
    const a = i * GOLDEN + 0.6;
    const d = 11 + 7.2 * Math.sqrt(i + 0.3);
    return {
      id: p.id,
      center: [Math.cos(a) * d, Math.sin(i * 1.7) * 1.6, Math.sin(a) * d],
      radius: planetRadius(p.count),
    };
  });
}

/** Orbit parameters for a planet's members: shells of growing capacity. */
export function layoutMembers(planet, radius) {
  const out = [];
  let shell = 0, inShell = 0, cap = 10;
  (planet.members || []).forEach((m) => {
    if (inShell >= cap) { shell++; inShell = 0; cap = Math.round(cap * 1.45) + 4; }
    const h1 = hash01(m.id, 1), h2 = hash01(m.id, 2), h3 = hash01(m.id, 3);
    const orbit = radius * 1.75 + shell * (0.55 + radius * 0.12) + h3 * 0.3;
    out.push({
      id: m.id,
      orbit,
      incl: (h1 - 0.5) * 0.9,              // radians, ±26°
      node: h2 * Math.PI * 2,              // ascending node
      phase: (inShell / cap) * Math.PI * 2 + h3 * 0.4,
      speed: 0.22 / Math.sqrt(orbit),      // rad/s, Kepler-ish
      size: 1 + Math.min(2.2, Math.log2(1 + (m.weight || 0))),
    });
    inShell++;
  });
  return out;
}

export function memberPosition(o, center, t, out = [0, 0, 0]) {
  const a = o.phase + t * o.speed;
  const x = Math.cos(a) * o.orbit, z = Math.sin(a) * o.orbit;
  const ci = Math.cos(o.incl), si = Math.sin(o.incl);
  const y = z * si, zz = z * ci;                       // tilt about x
  const cn = Math.cos(o.node), sn = Math.sin(o.node);  // spin about y
  out[0] = center[0] + x * cn - zz * sn;
  out[1] = center[1] + y;
  out[2] = center[2] + x * sn + zz * cn;
  return out;
}

// --- matrices (column-major, like WebGL) -----------------------------------
export function perspective(fovy, aspect, near, far) {
  const f = 1 / Math.tan(fovy / 2), nf = 1 / (near - far);
  return [f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) * nf, -1, 0, 0, 2 * far * near * nf, 0];
}

const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const norm = (a) => { const l = Math.hypot(a[0], a[1], a[2]) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

export function lookAt(eye, target, up = [0, 1, 0]) {
  const z = norm(sub(eye, target)), x = norm(cross(up, z)), y = cross(z, x);
  return [x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0,
    -dot(x, eye), -dot(y, eye), -dot(z, eye), 1];
}

export function mul(a, b) {
  const o = new Array(16).fill(0);
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
    let s = 0;
    for (let k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k];
    o[c * 4 + r] = s;
  }
  return o;
}

/** World point → {x, y} CSS pixels, depth (view-space distance), and
 *  whether it is in front of the camera. */
export function project(viewProj, p, w, h) {
  const x = viewProj[0] * p[0] + viewProj[4] * p[1] + viewProj[8] * p[2] + viewProj[12];
  const y = viewProj[1] * p[0] + viewProj[5] * p[1] + viewProj[9] * p[2] + viewProj[13];
  const cw = viewProj[3] * p[0] + viewProj[7] * p[1] + viewProj[11] * p[2] + viewProj[15];
  if (cw <= 1e-4) return { x: 0, y: 0, depth: cw, front: false };
  return { x: (x / cw * 0.5 + 0.5) * w, y: (1 - (y / cw * 0.5 + 0.5)) * h, depth: cw, front: true };
}

// --- camera -----------------------------------------------------------------
export function camEye(cam) {
  const cp = Math.cos(cam.pitch);
  return [cam.target[0] + cam.dist * cp * Math.sin(cam.yaw),
    cam.target[1] + cam.dist * Math.sin(cam.pitch),
    cam.target[2] + cam.dist * cp * Math.cos(cam.yaw)];
}

export function clampCam(cam) {
  cam.pitch = Math.max(-1.35, Math.min(1.35, cam.pitch));
  cam.dist = Math.max(cam.minDist ?? 3, Math.min(cam.maxDist ?? 260, cam.dist));
  return cam;
}

const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

/** A fly-to: interpolate target + distance (and yaw the short way round). */
export function flyStep(from, to, t) {
  const k = ease(Math.max(0, Math.min(1, t)));
  let dy = to.yaw - from.yaw;
  dy = ((dy + Math.PI) % (2 * Math.PI) + 2 * Math.PI) % (2 * Math.PI) - Math.PI;
  return {
    target: from.target.map((v, i) => v + (to.target[i] - v) * k),
    dist: from.dist + (to.dist - from.dist) * k,
    yaw: from.yaw + dy * k,
    pitch: from.pitch + (to.pitch - from.pitch) * k,
  };
}

/** Where the camera should sit to frame a planet and its moons. */
export function framePlanet(center, radius, outerOrbit, cam) {
  return {
    target: [...center],
    dist: Math.max(radius * 7, (outerOrbit || radius * 2) * 3.6),
    yaw: Math.atan2(center[0], center[2]) + Math.PI * 0.72,   // three-quarter lit by the core
    pitch: Math.max(0.18, Math.min(0.6, cam.pitch)),
  };
}

export function overview(layout) {
  const far = Math.max(20, ...layout.map((l) => Math.hypot(l.center[0], l.center[2]) + l.radius));
  return { target: [0, 0, 0], dist: far * 2.05, yaw: 0.5, pitch: 0.62 };
}

// --- picking ------------------------------------------------------------------
/** Nearest hit under (x, y): planets by their projected disc, members within
 *  `slop` px. Members win over a planet behind them; the nearer one wins. */
export function pick({ x, y }, planets, members, slop = 10) {
  let best = null;
  for (const p of planets) {
    if (!p.front) continue;
    const d = Math.hypot(p.x - x, p.y - y);
    if (d <= Math.max(p.r, 8) && (!best || p.depth < best.depth)) best = { kind: "planet", id: p.id, depth: p.depth };
  }
  let bm = null, bd = slop;
  for (const m of members) {
    if (!m.front) continue;
    const d = Math.hypot(m.x - x, m.y - y);
    if (d < bd || (d === bd && bm && m.depth < bm.depth)) { bd = d; bm = m; }
  }
  if (bm && (!best || bm.depth < best.depth + 0.5)) return { kind: "member", id: bm.id, planet: bm.planet, depth: bm.depth };
  return best;
}

// --- search -----------------------------------------------------------------
const fold = (s) => String(s || "").toLowerCase().normalize("NFKD").replace(/[̀-ͯ]/g, "");

/** Members whose label/sub contain the query (prefix hits first), then planets. */
export function search(planets, q, limit = 12) {
  const n = fold(q).trim();
  if (!n) return [];
  const hits = [];
  for (const p of planets) {
    const pl = fold(p.label);
    if (pl.includes(n)) hits.push({ kind: "planet", id: p.id, label: p.label, planet: p.id, score: pl.startsWith(n) ? 0 : 1 });
    for (const m of p.members || []) {
      const l = fold(m.label), s = fold(m.sub);
      if (l.includes(n) || s.includes(n)) {
        hits.push({ kind: "member", id: m.id, label: m.label, planet: p.id, planetLabel: p.label,
          score: l.startsWith(n) ? 0 : l.includes(" " + n) ? 1 : l.includes(n) ? 2 : 3 });
      }
    }
  }
  hits.sort((a, b) => a.score - b.score || a.label.localeCompare(b.label));
  return hits.slice(0, limit);
}

// --- theme → shader ------------------------------------------------------------
export function hexToRgb(h) {
  const s = String(h || "").replace("#", "");
  if (!/^[0-9a-fA-F]{6}$/.test(s)) return [1, 1, 1];
  return [0, 2, 4].map((i) => parseInt(s.slice(i, i + 2), 16) / 255);
}

/** The per-instance numbers the planet shader reads, from a theme. */
export function themeUniforms(theme, id = "") {
  const t = theme || {};
  const pal = t.palette || {}, at = t.atmosphere || {}, rg = t.rings || {};
  return {
    preset: Math.max(0, PRESETS.indexOf(t.surface)),
    seed: hash01(id, 7) * 100,
    primary: hexToRgb(pal.primary), secondary: hexToRgb(pal.secondary), accent: hexToRgb(pal.accent),
    atmo: hexToRgb(at.color), density: Math.max(0, Math.min(1, at.density ?? 0.4)),
    glow: Math.max(0, Math.min(1, t.glow ?? 0.3)),
    rings: !!rg.enabled, ringColor: hexToRgb(rg.color),
    ringTilt: Math.max(-60, Math.min(60, rg.tilt ?? 0)) * Math.PI / 180,
    ringWidth: Math.max(0.1, Math.min(1, rg.width ?? 0.5)),
  };
}

/** "this planet" → "the <label> planet", so chat resolves the selection. */
export function resolveThisPlanet(text, label) {
  if (!label) return text;
  return String(text).replace(/\b(this|that|the selected|current)\s+planet\b/gi, `the ${label} planet`)
    .replace(/^(make|give|turn|paint|set)\s+(it|this|that)\b/i, `$1 the ${label} planet`);
}

/** Frame-rate policy: interacting → 60, recently active → 30, idle → 8,
 *  reduced motion with nothing to do → 0 (no frames). */
export function targetFps({ dragging, flying, sinceInputMs, reduced, dirty }) {
  if (dragging || flying) return 60;
  if (sinceInputMs < 1500) return 30;
  if (reduced) return dirty ? 30 : 0;
  return 8;
}

/** Dynamic resolution: step the render scale down when frames are late,
 *  creep back up with headroom (quantised so the canvas isn't resized often). */
export function governor(state, dtMs, fps) {
  const target = 1000 / fps;
  if (dtMs > target * 1.6) { state.slow++; state.fast = 0; }
  else if (dtMs < target * 1.15) { state.fast++; state.slow = Math.max(0, state.slow - 1); }
  if (state.slow >= 8 && state.quality > 0.5) { state.quality = Math.max(0.5, state.quality - 0.125); state.slow = 0; }
  if (state.fast >= fps * 4 && state.quality < 1) { state.quality = Math.min(1, state.quality + 0.125); state.fast = 0; }
  return state.quality;
}
