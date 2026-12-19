// Galaxy map — WebGL2 renderer. No dependencies (design: docs/superpowers/
// specs/2026-12-13-galaxy-map-design.md §1). Five cheap draws:
//   stars (static points) · planets, opaque pass (analytic ray–sphere
//   impostors, procedural surface per preset) · rings (instanced annuli) ·
//   members (instanced point sprites) + edges (lines, only when selected) ·
//   planets, halo pass (atmosphere scatter + glow, additive).
// The view owns the camera, frame pacing and dynamic resolution; this module
// only draws what it is given.

const PLANET_VS = `#version 300 es
layout(location=0) in vec2 aCorner;
layout(location=1) in vec4 aCenterR;     // xyz centre, w radius
layout(location=2) in vec4 aParams;      // preset, seed, glow, density
layout(location=3) in vec3 aPrimary;
layout(location=4) in vec3 aSecondary;
layout(location=5) in vec3 aAccent;
layout(location=6) in vec4 aAtmo;        // rgb, highlight (0 none, 1 hover, 2 selected)
uniform mat4 uView, uProj;
uniform float uPass, uViewportH;
out vec3 vPos; out vec3 vCenter; out float vR; out float vPad;
flat out vec4 vParams; flat out vec3 vP; flat out vec3 vS; flat out vec3 vA; flat out vec4 vAtmo;
out float vPx;
void main(){
  vec4 c = uView * vec4(aCenterR.xyz, 1.0);
  float r = aCenterR.w;
  // the quad grows to hold the halo in the glow pass
  float pad = uPass > 0.5 ? 1.25 + aParams.z * 1.6 + aParams.w * 0.25 + (aAtmo.w > 0.5 ? 0.35 : 0.0) : 1.02;
  // billboard slightly toward the camera so the sphere's silhouette is covered
  vec3 toCam = normalize(-c.xyz);
  vec3 right = normalize(cross(vec3(0.0,1.0,0.0), toCam));
  if (length(cross(vec3(0.0,1.0,0.0), toCam)) < 1e-3) right = vec3(1.0,0.0,0.0);
  vec3 up = cross(toCam, right);
  float grow = r / max(0.2, sqrt(max(dot(c.xyz,c.xyz) - r*r, 1e-4)) / length(c.xyz)); // silhouette radius on the billboard plane
  vec3 p = c.xyz + (right * aCorner.x + up * aCorner.y) * grow * pad + toCam * r;
  vPos = p; vCenter = c.xyz; vR = r; vPad = pad;
  vParams = aParams; vP = aPrimary; vS = aSecondary; vA = aAccent; vAtmo = aAtmo;
  vPx = r * uProj[1][1] * 0.5 * uViewportH / max(0.1, -c.z);
  gl_Position = uProj * vec4(p, 1.0);
}`;

const NOISE = `
float h31(vec3 p){ p = fract(p*0.3183099 + 0.1); p *= 17.0; return fract(p.x*p.y*p.z*(p.x+p.y+p.z)); }
float vnoise(vec3 x){
  vec3 i = floor(x), f = fract(x); f = f*f*(3.0-2.0*f);
  return mix(mix(mix(h31(i),h31(i+vec3(1,0,0)),f.x), mix(h31(i+vec3(0,1,0)),h31(i+vec3(1,1,0)),f.x),f.y),
             mix(mix(h31(i+vec3(0,0,1)),h31(i+vec3(1,0,1)),f.x), mix(h31(i+vec3(0,1,1)),h31(i+vec3(1,1,1)),f.x),f.y), f.z);
}
float fbm(vec3 p, int oct){
  float a = 0.5, s = 0.0;
  for (int i = 0; i < 4; i++){ if (i >= oct) break; s += a*vnoise(p); p = p*2.03 + 7.1; a *= 0.5; }
  return s / (1.0 - pow(0.5, float(oct)));
}`;

const PLANET_FS = `#version 300 es
precision highp float;
in vec3 vPos; in vec3 vCenter; in float vR; in float vPad; in float vPx;
flat in vec4 vParams; flat in vec3 vP; flat in vec3 vS; flat in vec3 vA; flat in vec4 vAtmo;
uniform mat4 uProj; uniform mat3 uInvViewRot; uniform vec3 uLightV; uniform float uTime, uPass;
out vec4 o;
${NOISE}
vec3 surface(int preset, vec3 n, float seed, int oct, out float emissive, out float spec){
  emissive = 0.0; spec = 0.05;
  vec3 q = n + seed;
  if (preset == 1) {            // gas: banded, swirled
    float w = fbm(q*2.2 + vec3(uTime*0.015,0.0,0.0), oct);
    float b = sin((n.y + 0.22*w) * 15.0) * 0.5 + 0.5;
    float storm = smoothstep(0.72, 0.8, fbm(q*4.0, oct));
    return mix(mix(vS, vP, b), vA, storm*0.8);
  }
  if (preset == 2) {            // ice: bright, cracked
    float f = fbm(q*3.5, oct);
    float crack = 1.0 - smoothstep(0.0, 0.06, abs(vnoise(q*7.0) - 0.5));
    spec = 0.5;
    return mix(mix(vP, vA, f), vS, crack*0.7);
  }
  if (preset == 3) {            // desert: dunes
    float f = fbm(q*2.5, oct);
    float dune = sin(n.x*26.0 + n.z*9.0 + f*9.0) * 0.5 + 0.5;
    return mix(vS, vP, 0.35 + 0.45*f + 0.25*dune*f);
  }
  if (preset == 4) {            // ocean: water + islands
    float f = fbm(q*2.6, oct);
    float land = smoothstep(0.58, 0.62, f);
    spec = 0.7 * (1.0 - land);
    return mix(mix(vS, vP, f*1.2), vA, land);
  }
  if (preset == 5) {            // lava: dark crust, glowing cracks
    float c = 1.0 - abs(vnoise(q*4.0)*2.0 - 1.0);
    float c2 = 1.0 - abs(vnoise(q*9.0 + 3.0)*2.0 - 1.0);
    emissive = pow(c, 10.0) + 0.5*pow(c2, 14.0);
    return vS * 0.35 + vP * 0.12 * fbm(q*3.0, oct);
  }
  if (preset == 6) {            // crystal: facets
    vec3 cell = floor(q*5.0);
    float h = h31(cell);
    spec = 0.9;
    return mix(vP, vA, h) * (0.75 + 0.35*h31(cell+3.0));
  }
  if (preset == 7) {            // verdant: continents, oceans, clouds
    float f = fbm(q*2.2, oct);
    float land = smoothstep(0.48, 0.52, f);
    float cloud = smoothstep(0.55, 0.75, fbm(q*3.0 + vec3(uTime*0.01), oct));
    spec = 0.4 * (1.0 - land);
    vec3 c = mix(vS, vP * (0.8 + 0.4*f), land);
    return mix(c, vec3(0.95), cloud*0.55);
  }
  // rocky: mottled + craters
  float f = fbm(q*3.0, oct);
  float cr = smoothstep(0.62, 0.66, vnoise(q*6.0)) - smoothstep(0.66, 0.72, vnoise(q*6.0));
  return mix(vS, vP, f) + vA*cr*0.25 - 0.08*smoothstep(0.66, 0.7, vnoise(q*6.0));
}
void main(){
  vec3 rd = normalize(vPos);                 // camera at origin, view space
  vec3 oc = -vCenter;
  float b = dot(oc, rd), c = dot(oc, oc) - vR*vR, h = b*b - c;
  bool hit = h > 0.0;
  if (uPass < 0.5) {
    if (!hit) discard;
    float t = -b - sqrt(h);
    vec3 pv = rd * t;
    vec3 nv = normalize(pv - vCenter);
    vec4 clip = uProj * vec4(pv, 1.0);
    gl_FragDepth = clip.z / clip.w * 0.5 + 0.5;
    // object-space normal (world orientation + slow spin) for the texture
    vec3 nw = uInvViewRot * nv;
    float sp = uTime * 0.03 * (0.6 + fract(vParams.y));
    float cs = cos(sp), sn = sin(sp);
    vec3 n = vec3(cs*nw.x - sn*nw.z, nw.y, sn*nw.x + cs*nw.z);
    int oct = vPx < 26.0 ? 1 : (vPx < 90.0 ? 2 : 3);
    float em, spec;
    vec3 alb = surface(int(vParams.x + 0.5), n, vParams.y, oct, em, spec);
    vec3 L = normalize(uLightV - vCenter);
    float diff = max(dot(nv, L), 0.0);
    float wrap = max(dot(nv, L) * 0.5 + 0.5, 0.0);
    vec3 H = normalize(L - rd);
    float s = pow(max(dot(nv, H), 0.0), 40.0) * spec;
    float fres = pow(1.0 - max(dot(nv, -rd), 0.0), 3.0);
    vec3 col = alb * (0.2 + 0.95*diff + 0.15*wrap) + s*0.6 + vP*em*1.6 + vA*em*0.6;
    col = mix(col, vAtmo.rgb, fres * vParams.w * 0.85 * (0.35 + 0.65*wrap));
    o = vec4(col, 1.0);
  } else {
    // halo: atmosphere scatter just outside the limb + a soft glow; additive
    if (hit) discard;
    float d = length(cross(rd, vCenter));    // ray's closest distance to the centre
    float x = (d - vR) / vR;                 // 0 at the limb
    vec3 L = normalize(uLightV - vCenter);
    vec3 side = normalize(cross(cross(rd, vCenter), rd));
    float lit = 0.45 + 0.55 * max(dot(side, L), 0.0);
    float atm = exp(-x * (11.0 - vParams.w*6.0)) * vParams.w * lit;
    float glow = exp(-x * 3.2) * vParams.z * 0.55;
    vec3 col = vAtmo.rgb * atm * 0.9 + mix(vP, vA, 0.5) * glow;
    if (vAtmo.w > 0.5) {                     // hover/selection ring
      float ring = 1.0 - smoothstep(0.0, 0.035, abs(x - 0.32));
      col += vec3(0.78, 0.7, 1.0) * ring * (vAtmo.w > 1.5 ? 0.9 : 0.5);
    }
    float edge = 1.0 - smoothstep(vPad*0.82, vPad, d / vR);
    o = vec4(col * edge, 0.0);
  }
}`;

const RING_VS = `#version 300 es
layout(location=0) in vec2 aCorner;
layout(location=1) in vec4 aCenterR;
layout(location=2) in vec4 aRing;        // tilt, yaw, width, alpha
layout(location=3) in vec3 aColor;
uniform mat4 uView, uProj;
out vec2 vUV; flat out vec4 vRing; flat out vec3 vColor; flat out float vR;
void main(){
  float r = aCenterR.w, outer = r * (1.55 + aRing.z * 1.35);
  float ct = cos(aRing.x), st = sin(aRing.x), cy = cos(aRing.y), sy = sin(aRing.y);
  vec3 u = vec3(cy, 0.0, sy);
  vec3 v = vec3(-sy*ct, st, cy*ct);
  vec3 p = aCenterR.xyz + (u*aCorner.x + v*aCorner.y) * outer;
  vUV = aCorner * outer / r; vRing = aRing; vColor = aColor; vR = r;
  gl_Position = uProj * uView * vec4(p, 1.0);
}`;

const RING_FS = `#version 300 es
precision highp float;
in vec2 vUV; flat in vec4 vRing; flat in vec3 vColor; flat in float vR;
out vec4 o;
void main(){
  float d = length(vUV);                    // in planet radii
  float inner = 1.3, outer = 1.55 + vRing.z * 1.35;
  if (d < inner || d > outer) discard;
  float k = (d - inner) / (outer - inner);
  float bands = 0.55 + 0.45*sin(k*38.0)*sin(k*11.0 + 1.3);
  float a = smoothstep(0.0, 0.08, k) * (1.0 - smoothstep(0.86, 1.0, k)) * bands * 0.75 * vRing.w;
  o = vec4(vColor * a, a);
}`;

const POINT_VS = `#version 300 es
layout(location=0) in vec3 aPos;
layout(location=1) in vec4 aColorSize;   // rgb, size
layout(location=2) in float aFlag;       // 0 normal, 1 dim, 2 hover, 3 selected, 4 star
uniform mat4 uView, uProj; uniform float uViewportH, uPxScale;
out vec3 vColor; out float vFlag;
void main(){
  vec4 v = uView * vec4(aPos, 1.0);
  gl_Position = uProj * v;
  float px;
  if (aFlag > 3.5) px = aColorSize.w * uPxScale;               // stars: fixed size
  else px = clamp(aColorSize.w * 0.17 * uProj[1][1] * 0.5 * uViewportH / max(0.1, -v.z), 1.6, 15.0) * uPxScale;
  if (aFlag > 1.5 && aFlag < 3.5) px = max(px * 1.6, 7.0 * uPxScale);
  gl_PointSize = px;
  vColor = aColorSize.rgb; vFlag = aFlag;
}`;

const POINT_FS = `#version 300 es
precision mediump float;
in vec3 vColor; in float vFlag;
out vec4 o;
void main(){
  vec2 q = gl_PointCoord * 2.0 - 1.0;
  float d = dot(q, q);
  if (d > 1.0) discard;
  float core = 1.0 - smoothstep(0.0, 0.55, d);
  float a = (vFlag > 3.5) ? (1.0 - d) : (0.35 + 0.65 * (1.0 - smoothstep(0.35, 1.0, d)));
  vec3 c = vColor * (0.75 + 0.6*core);
  if (vFlag > 0.5 && vFlag < 1.5) { a *= 0.28; }
  if (vFlag > 1.5 && vFlag < 3.5) { float rim = smoothstep(0.55, 0.75, d) * (1.0 - smoothstep(0.85, 1.0, d)); c += vec3(0.9,0.85,1.0)*rim; a = max(a, rim); }
  o = vec4(c * a, a);
}`;

const LINE_VS = `#version 300 es
layout(location=0) in vec3 aPos;
uniform mat4 uView, uProj;
void main(){ gl_Position = uProj * uView * vec4(aPos, 1.0); }`;
const LINE_FS = `#version 300 es
precision mediump float;
uniform vec4 uColor; out vec4 o;
void main(){ o = vec4(uColor.rgb * uColor.a, uColor.a); }`;

function compile(gl, vs, fs) {
  const mk = (type, src) => {
    const s = gl.createShader(type);
    gl.shaderSource(s, src);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  };
  const p = gl.createProgram();
  gl.attachShader(p, mk(gl.VERTEX_SHADER, vs));
  gl.attachShader(p, mk(gl.FRAGMENT_SHADER, fs));
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
  const u = {};
  const n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS);
  for (let i = 0; i < n; i++) { const name = gl.getActiveUniform(p, i).name; u[name] = gl.getUniformLocation(p, name); }
  return { p, u };
}

const PLANET_STRIDE = 4 + 4 + 3 + 3 + 3 + 4;   // floats per planet instance
const RING_STRIDE = 4 + 4 + 3;

export function createRenderer(canvas) {
  const gl = canvas.getContext("webgl2", { antialias: false, alpha: false, premultipliedAlpha: true,
    powerPreference: "low-power", preserveDrawingBuffer: false });
  if (!gl) return null;
  const planetProg = compile(gl, PLANET_VS, PLANET_FS);
  const ringProg = compile(gl, RING_VS, RING_FS);
  const pointProg = compile(gl, POINT_VS, POINT_FS);
  const lineProg = compile(gl, LINE_VS, LINE_FS);

  const quad = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, quad);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);

  function instancedVao(buf, layout, stride) {
    const vao = gl.createVertexArray();
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, quad);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    let off = 0;
    layout.forEach((size, i) => {
      gl.enableVertexAttribArray(i + 1);
      gl.vertexAttribPointer(i + 1, size, gl.FLOAT, false, stride * 4, off * 4);
      gl.vertexAttribDivisor(i + 1, 1);
      off += size;
    });
    gl.bindVertexArray(null);
    return vao;
  }
  const planetBuf = gl.createBuffer();
  const planetVao = instancedVao(planetBuf, [4, 4, 3, 3, 3, 4], PLANET_STRIDE);
  const ringBuf = gl.createBuffer();
  const ringVao = instancedVao(ringBuf, [4, 4, 3], RING_STRIDE);

  function pointsVao(posBuf, attrBuf, flagBuf) {
    const vao = gl.createVertexArray();
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, posBuf);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, attrBuf);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(1, 4, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, flagBuf);
    gl.enableVertexAttribArray(2);
    gl.vertexAttribPointer(2, 1, gl.FLOAT, false, 0, 0);
    gl.bindVertexArray(null);
    return vao;
  }
  const mPos = gl.createBuffer(), mAttr = gl.createBuffer(), mFlag = gl.createBuffer();
  const memberVao = pointsVao(mPos, mAttr, mFlag);
  const sPos = gl.createBuffer(), sAttr = gl.createBuffer(), sFlag = gl.createBuffer();
  const starVao = pointsVao(sPos, sAttr, sFlag);
  const lineBuf = gl.createBuffer();
  const lineVao = gl.createVertexArray();
  gl.bindVertexArray(lineVao);
  gl.bindBuffer(gl.ARRAY_BUFFER, lineBuf);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
  gl.bindVertexArray(null);

  // static starfield + the violet core (IO itself)
  let nStars = 0;
  (function stars() {
    const N = 1400, pos = [], attr = [], flag = [];
    let s = 1234567;
    const rnd = () => ((s = Math.imul(s ^ (s >>> 15), 2246822507) ^ Math.imul(s ^ (s >>> 13), 3266489909)) >>> 0) / 4294967296;
    for (let i = 0; i < N; i++) {
      const u = rnd() * 2 - 1, a = rnd() * Math.PI * 2, r = 380 + rnd() * 200;
      const q = Math.sqrt(1 - u * u);
      pos.push(Math.cos(a) * q * r, u * r * 0.6, Math.sin(a) * q * r);
      const w = 0.35 + rnd() * 0.5, tint = rnd();
      attr.push(w * (0.8 + 0.2 * tint), w * 0.8, w * (0.9 + 0.3 * (1 - tint)), 1 + rnd() * 1.6);
      flag.push(4);
    }
    // core: a few stacked soft points read as a glow
    for (const [sz, c] of [[90, [0.16, 0.05, 0.38]], [44, [0.42, 0.22, 0.9]], [16, [0.9, 0.85, 1.0]]]) {
      pos.push(0, 0, 0); attr.push(...c, sz); flag.push(4);
    }
    nStars = pos.length / 3;
    gl.bindBuffer(gl.ARRAY_BUFFER, sPos); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(pos), gl.STATIC_DRAW);
    gl.bindBuffer(gl.ARRAY_BUFFER, sAttr); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(attr), gl.STATIC_DRAW);
    gl.bindBuffer(gl.ARRAY_BUFFER, sFlag); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(flag), gl.STATIC_DRAW);
  })();

  let nPlanets = 0, nRings = 0, nMembers = 0, nLines = 0;
  let planetData = new Float32Array(0), memberPosData = new Float32Array(0);

  return {
    gl,
    /** planets: [{center, radius, u (themeUniforms), highlight}] */
    setPlanets(planets) {
      nPlanets = planets.length;
      if (planetData.length !== nPlanets * PLANET_STRIDE) planetData = new Float32Array(nPlanets * PLANET_STRIDE);
      const rings = [];
      planets.forEach((p, i) => {
        const o = i * PLANET_STRIDE, u = p.u;
        planetData.set([...p.center, p.radius, u.preset, u.seed, u.glow, u.density,
          ...u.primary, ...u.secondary, ...u.accent, ...u.atmo, p.highlight || 0], o);
        if (u.rings) rings.push(...p.center, p.radius, u.ringTilt, (u.seed * 0.37) % 6.283, u.ringWidth, 1, ...u.ringColor);
      });
      nRings = rings.length / RING_STRIDE;
      gl.bindBuffer(gl.ARRAY_BUFFER, planetBuf);
      gl.bufferData(gl.ARRAY_BUFFER, planetData, gl.DYNAMIC_DRAW);
      gl.bindBuffer(gl.ARRAY_BUFFER, ringBuf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(rings), gl.DYNAMIC_DRAW);
    },
    /** attrs: Float32Array rgb+size per member; flags: Float32Array */
    setMemberStyle(attrs, flags) {
      nMembers = flags.length;
      gl.bindBuffer(gl.ARRAY_BUFFER, mAttr); gl.bufferData(gl.ARRAY_BUFFER, attrs, gl.DYNAMIC_DRAW);
      gl.bindBuffer(gl.ARRAY_BUFFER, mFlag); gl.bufferData(gl.ARRAY_BUFFER, flags, gl.DYNAMIC_DRAW);
      if (memberPosData.length !== nMembers * 3) {
        memberPosData = new Float32Array(nMembers * 3);
        gl.bindBuffer(gl.ARRAY_BUFFER, mPos); gl.bufferData(gl.ARRAY_BUFFER, memberPosData.byteLength, gl.STREAM_DRAW);
      }
    },
    setMemberPositions(pos) {
      gl.bindBuffer(gl.ARRAY_BUFFER, mPos);
      gl.bufferSubData(gl.ARRAY_BUFFER, 0, pos.subarray(0, nMembers * 3));
    },
    setLines(pos) {
      nLines = pos.length / 3;
      gl.bindBuffer(gl.ARRAY_BUFFER, lineBuf);
      gl.bufferData(gl.ARRAY_BUFFER, pos, gl.STREAM_DRAW);
    },
    draw({ view, proj, invViewRot, lightV, time, width, height, pxScale }) {
      gl.viewport(0, 0, width, height);
      gl.clearColor(0, 0, 0, 1);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);     // premultiplied

      // stars + core: behind everything, no depth
      gl.disable(gl.DEPTH_TEST);
      gl.useProgram(pointProg.p);
      gl.uniformMatrix4fv(pointProg.u.uView, false, view);
      gl.uniformMatrix4fv(pointProg.u.uProj, false, proj);
      gl.uniform1f(pointProg.u.uViewportH, height);
      gl.uniform1f(pointProg.u.uPxScale, pxScale);
      gl.bindVertexArray(starVao);
      gl.drawArrays(gl.POINTS, 0, nStars);

      // planets, opaque surfaces (write depth)
      gl.enable(gl.DEPTH_TEST);
      gl.depthMask(true);
      gl.useProgram(planetProg.p);
      const pu = planetProg.u;
      gl.uniformMatrix4fv(pu.uView, false, view);
      gl.uniformMatrix4fv(pu.uProj, false, proj);
      gl.uniformMatrix3fv(pu.uInvViewRot, false, invViewRot);
      gl.uniform3fv(pu.uLightV, lightV);
      gl.uniform1f(pu.uTime, time);
      gl.uniform1f(pu.uViewportH, height);
      gl.uniform1f(pu.uPass, 0);
      gl.bindVertexArray(planetVao);
      if (nPlanets) gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, nPlanets);

      // translucent layers: depth-tested, no depth writes
      gl.depthMask(false);
      if (nRings) {
        gl.useProgram(ringProg.p);
        gl.uniformMatrix4fv(ringProg.u.uView, false, view);
        gl.uniformMatrix4fv(ringProg.u.uProj, false, proj);
        gl.bindVertexArray(ringVao);
        gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, nRings);
      }
      if (nLines) {
        gl.useProgram(lineProg.p);
        gl.uniformMatrix4fv(lineProg.u.uView, false, view);
        gl.uniformMatrix4fv(lineProg.u.uProj, false, proj);
        gl.uniform4f(lineProg.u.uColor, 0.72, 0.62, 1.0, 0.16);
        gl.bindVertexArray(lineVao);
        gl.drawArrays(gl.LINES, 0, nLines);
      }
      if (nMembers) {
        gl.useProgram(pointProg.p);
        gl.bindVertexArray(memberVao);
        gl.drawArrays(gl.POINTS, 0, nMembers);
      }
      // planet halos: additive
      gl.blendFunc(gl.ONE, gl.ONE);
      gl.useProgram(planetProg.p);
      gl.uniform1f(pu.uPass, 1);
      gl.bindVertexArray(planetVao);
      if (nPlanets) gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, nPlanets);
      gl.depthMask(true);
      gl.bindVertexArray(null);
    },
    destroy() { gl.getExtension("WEBGL_lose_context")?.loseContext(); },
  };
}
