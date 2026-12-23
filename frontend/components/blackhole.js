// IO idle presence, black-hole edition: a real-time ray-traced Schwarzschild
// black hole in WebGL2. One fragment shader bends a ray per pixel along the
// photon geodesic (x'' = -1.5 h² x / r⁵, rs = 1), so the shadow, the photon
// ring and the lensed top/bottom images of the disk come from the physics, not
// from sprites. The accretion disk is emissive (thin or volumetric), Doppler-
// beamed and gravitationally redshifted; post adds HDR bloom from mipmaps.
//
// Same API as components/orb.js: BlackHole(host, {variant, size, mode})
// → { setMode, setLevel, el, destroy }. Local-first: no assets, no network.
//
// Variants (minimal → over the top): horizon, halo, gargantua, maelstrom, devourer.
// "nexus" is IO's persona (Gargantua refined): pitch black, a small centre and
// long tapering tails, framed to the canvas WIDTH so the tails always fit, and
// size-adaptive (see `adapt()`) so it reads from a 24px icon to fullscreen.
// Resolution: the scene renders at (up to) full device resolution within a
// pixel budget, and SUPERSAMPLES (up to 2×) when small, so it is never
// pixelated; post downsamples with the mip chain. Caps fps, pauses when hidden
// or off-screen, honours prefers-reduced-motion (renders a still).
//
// States: setMode(standby | listening | thinking | researching | speaking
// (alias replying)) blends to that state's palette, spin speed and brightness.

const VARIANTS = {
  // 0. The persona: a thick, filamentary, self-occluding accretion volume
  //    (modelled on reference renders of real accretion flows), purple.
  nexus: {
    label: "Nexus", under: 0, disk: 3, diskBright: 3.0, inner: 2.4, outer: 11, turb: 1.0, thick: 0.065,
    absorb: 4.0, jets: 0, stars: 0, nebula: 0, ring: 0.10, spots: 0, shock: 0, orbit: 0,
    incl: 0.30, dist: 47, steps: 200, frame: 1, zoomSmall: 1.6, freq: 15,
    bloom: 0.6, grain: 0, ca: 0, streak: 0, vignette: 0, exposure: 1.0, scale: 1,
  },
  // 1. A pure black shadow, a razor photon ring, lensed stars. Nothing else.
  horizon: {
    label: "Horizon", disk: 0, diskBright: 0, inner: 3, outer: 9, turb: 0, thick: 0,
    jets: 0, stars: 0.9, nebula: 0, ring: 1.0, spots: 0, shock: 0, orbit: 0,
    incl: 0.10, dist: 22, steps: 110,
    bloom: 0.35, grain: 0.02, ca: 0, streak: 0, vignette: 0.9, exposure: 1.0, scale: 0.75,
  },
  // 2. A thin, quiet disk: the classic lensed "halo" arc over the shadow.
  halo: {
    label: "Halo", disk: 1, diskBright: 0.9, inner: 3, outer: 10, turb: 0.35, thick: 0,
    jets: 0, stars: 0.55, nebula: 0, ring: 0.35, spots: 0, shock: 0, orbit: 0,
    incl: 0.13, dist: 24, steps: 130,
    bloom: 0.55, grain: 0.025, ca: 0, streak: 0, vignette: 0.9, exposure: 0.85, scale: 0.7,
  },
  // 3. Volumetric turbulent disk with Doppler beaming — the cinematic one.
  gargantua: {
    label: "Gargantua", disk: 2, diskBright: 2.1, inner: 2.6, outer: 12, turb: 0.85, thick: 0.045,
    jets: 0, stars: 0.5, nebula: 0.12, ring: 0.22, spots: 0, shock: 0, orbit: 0,
    incl: 0.19, dist: 26, steps: 170,
    bloom: 0.6, grain: 0.03, ca: 0.15, streak: 0, vignette: 1.0, exposure: 0.8, scale: 0.6,
  },
  // 4. Brighter, faster disk, polar plasma jets, infalling hot spots.
  maelstrom: {
    label: "Maelstrom", disk: 2, diskBright: 2.4, inner: 2.4, outer: 13, turb: 1.0, thick: 0.07,
    jets: 1.0, stars: 0.4, nebula: 0.15, ring: 0.25, spots: 1.0, shock: 0, orbit: 0.25,
    incl: 0.24, dist: 30, steps: 190,
    bloom: 0.8, grain: 0.035, ca: 0.2, streak: 0.25, vignette: 1.05, exposure: 0.85, scale: 0.55,
  },
  // 5. Everything: orbiting camera, nebula, jets, shockwaves, spaghettified
  //    infall, anamorphic streaks, heavy bloom and grain.
  devourer: {
    label: "Devourer", disk: 2, diskBright: 2.8, inner: 2.3, outer: 15, turb: 1.15, thick: 0.09,
    jets: 1.4, stars: 0.55, nebula: 0.28, ring: 0.35, spots: 1.6, shock: 1.0, orbit: 1.0,
    incl: 0.26, dist: 32, steps: 210,
    bloom: 0.8, grain: 0.05, ca: 0.3, streak: 0.5, vignette: 1.15, exposure: 0.78, scale: 0.5,
  },
};

export const BLACKHOLE_VARIANTS = Object.fromEntries(
  Object.entries(VARIANTS).map(([k, v]) => [k, v.label]));

const VERT = `#version 300 es
in vec2 aPos; out vec2 vUv;
void main(){ vUv = aPos*0.5+0.5; gl_Position = vec4(aPos,0.,1.); }`;

// ---------------------------------------------------------------- scene pass
const SCENE = `#version 300 es
precision highp float;
in vec2 vUv; out vec4 frag;
uniform vec2 uRes; uniform float uTime, uLevel, uSpin;
uniform float uDisk, uDiskBright, uInner, uOuter, uTurb, uThick, uJets, uStars,
              uNebula, uRing, uSpots, uShock, uOrbit, uIncl, uDist,
              uFall, uFrame, uZoom, uDetail, uFreq, uGain, uAbsorb, uUnder;
uniform vec3 uDeep, uMid, uHot;
uniform int uSteps;

// ---- noise (hash-based value noise, no textures)
float h13(vec3 p){ p = fract(p*0.1031); p += dot(p, p.zyx+31.32); return fract((p.x+p.y)*p.z); }
float vnoise(vec3 p){
  vec3 i = floor(p), f = fract(p); f = f*f*(3.-2.*f);
  return mix(mix(mix(h13(i),h13(i+vec3(1,0,0)),f.x), mix(h13(i+vec3(0,1,0)),h13(i+vec3(1,1,0)),f.x),f.y),
             mix(mix(h13(i+vec3(0,0,1)),h13(i+vec3(1,0,1)),f.x), mix(h13(i+vec3(0,1,1)),h13(i+vec3(1,1,1)),f.x),f.y), f.z);
}
float fbm2(vec3 p){ return (vnoise(p)*0.62 + vnoise(p*2.07 + 11.3)*0.38); }
float fbm(vec3 p){ float a=.5, s=0.; for(int i=0;i<3;i++){ s+=a*vnoise(p); p=p*2.03+17.1; a*=.5; } return s*1.14; }

// ---- purple / black emission ramp (t: 0 cold .. 1 white-hot), HDR-ish
vec3 ramp(float t){
  t = clamp(t, 0., 1.4);
  vec3 c = mix(vec3(0.0),               uDeep,                 smoothstep(0.00,0.25,t));
  c = mix(c, uMid,                      smoothstep(0.20,0.55,t));
  c = mix(c, mix(uMid, uHot, 0.45),     smoothstep(0.55,0.95,t));
  c = mix(c, uHot*1.4,                  smoothstep(1.00,1.40,t));
  return c;
}

// ---- background: lensed stars + optional nebula, by escape direction
vec3 sky(vec3 d){
  vec3 col = vec3(0.);
  if (uStars > 0.) {
    for (int k=0;k<2;k++){
      float sc = k==0 ? 210. : 480.;
      vec3 p = d*sc; vec3 c = floor(p); vec3 f = fract(p)-.5;
      f -= d*dot(f, d);              // distance on the sky, not through the cell
      float h = h13(c+float(k)*7.);
      float star = smoothstep(0.991, 1., h);
      float core = exp(-dot(f,f)*(k==0?40.:70.));
      vec3 tint = mix(vec3(0.75,0.7,1.), vec3(1.,0.85,1.), h13(c*1.7));
      col += tint*star*core*(k==0?1.3:0.6);
    }
    col *= uStars;
  }
  if (uNebula > 0.) {
    float n = fbm(d*2.4 + vec3(0.,0.,uTime*0.01));
    float n2 = fbm(d*5.1 + n*1.5);
    col += vec3(0.20,0.05,0.38)*pow(n2, 3.)*1.6*uNebula
         + vec3(0.05,0.0,0.12)*pow(n, 2.)*uNebula;
  }
  return col;
}

float kepler(float r){ return 1.0/(sqrt(2.)*pow(max(r,1.01),1.5)); }

// disk emission at point p (rs = 1); dop = Doppler factor
vec3 diskEmit(vec3 p, vec3 rayDir, float t){
  float r = length(p.xz);
  if (r < uInner*0.92 || r > uOuter) return vec3(0.);
  float phi = atan(p.z, p.x);
  // Keplerian shear with two crossfaded epochs so streaks never over-wind
  float T = 36.0, w = kepler(r)*uSpin*6.0;
  float ta = mod(t, T), tb = mod(t + T*0.5, T);
  float fa = abs(ta/T*2.-1.);  // weight of b
  vec3 qa = vec3(cos(phi - ta*w), sin(phi - ta*w), 0.);
  vec3 qb = vec3(cos(phi - tb*w), sin(phi - tb*w), 0.);
  float lr = log(r);
  float na = fbm(vec3(qa.xy*2.2, lr*uFreq) + vec3(0,0,p.y*3.));
  float nb = fbm(vec3(qb.xy*2.2, lr*uFreq) + vec3(5.,0,p.y*3.));
  float n = mix(na, nb, fa);
  float turbK = uTurb*mix(0.35, 1.0, uDetail);       // calmer when tiny: no shimmer
  float streak = mix(1.0, smoothstep(0.2, 0.85, n)*1.9, turbK);   // soft, never harsh
  // radial temperature: hottest just outside ISCO, cooling outward
  float x = (r - uInner)/(uOuter - uInner);
  float temp = uFall > 0.
    ? 1.15*pow(uInner/r, uFall)                     // slow falloff: long tails
    : 1.15 - 1.1*pow(clamp(x,0.,1.),0.55);
  temp *= smoothstep(uInner*0.92, uInner*1.08, r);
  temp *= mix(1.0, 0.55+0.6*n, turbK*0.8);
  // hot spots spiralling in (variant 4/5)
  if (uSpots > 0.) {
    for (int k=0;k<5;k++){
      float fk = float(k);
      float life = fract(t*0.035 + fk*0.21);
      float rk = mix(uOuter*0.85, uInner, life*life);
      float pk = fk*1.7 + t*kepler(rk)*uSpin*6.0;
      vec2 c = rk*vec2(cos(pk), sin(pk));
      vec2 dv = p.xz - c;
      // stretch along the orbit: tidal smearing
      vec2 tang = vec2(-sin(pk), cos(pk));
      float along = dot(dv, tang), across = dot(dv, vec2(cos(pk),sin(pk)));
      float g = exp(-(across*across*18. + along*along*(1.2 + 6.*(1.-life))));
      temp += g*uSpots*0.9*(0.6+life);
    }
  }
  // expanding shock rings (variant 5)
  if (uShock > 0.) {
    float ph = fract(t*0.06);
    float rs = mix(uInner, uOuter, ph);
    temp += exp(-pow((r - rs)*2.2, 2.))*(1.-ph)*uShock*0.9;
  }
  // Doppler beaming + gravitational redshift
  vec3 vdir = normalize(vec3(-p.z, 0., p.x));
  float v = sqrt(0.5/max(r-1.,0.2));
  v = min(v, 0.7);
  float cosT = dot(vdir, -rayDir);
  float gam = inversesqrt(1.-v*v);
  float D = 1.0/(gam*(1.0 - v*cosT));
  float grav = sqrt(max(1.0 - 1.0/r, 0.0));
  float g = D*grav;
  float beam = min(pow(g, 2.6), 3.0);
  vec3 col = ramp(temp*mix(0.75, 1.15, clamp(g-0.4,0.,1.)))*beam;
  col *= streak;                               // turbulent streaks
  // soft fade at the outer edge
  col *= smoothstep(uOuter, uOuter*(uFall > 0. ? 0.45 : 0.7), r);
  return col*uDiskBright*(0.35 + 0.6*uLevel)*0.45*uGain;
}

// Filamentary accretion VOLUME (disk mode 3). Returns emission (rgb) and
// density (a). Strands are long along the orbit and thin across it, vary with
// height, shear with Keplerian speed; the loop absorbs front-to-back so near
// strands occlude far ones — that self-occlusion is what reads as depth.
vec4 diskVol(vec3 p, vec3 rayDir, float t){
  float r = length(p.xz);
  if (r < uInner*0.8 || r > uOuter) return vec4(0.);
  float H = uThick*r + 0.06;
  float vy = p.y/H;
  float vy2 = vy*vy;
  float vert = exp(-vy2*vy2);                          // slab-like: a defined top/bottom
  if (vert < 0.015) return vec4(0.);
  float phi = atan(p.z, p.x);
  float T = 30.0, w = kepler(r)*6.0;
  float ta = mod(t, T), tb = mod(t + T*0.5, T);
  float fa = abs(ta/T*2.-1.);
  float lr = log(r);
  float K = mix(9.0, uFreq, uDetail);                 // fewer strands when tiny
  float pa = phi - ta*w, pb = phi - tb*w;
  float na = fbm2(vec3(cos(pa)*0.95, sin(pa)*0.95, lr*K + vy*0.3));
  float nb = fbm2(vec3(cos(pb)*0.95, sin(pb)*0.95, lr*K + vy*0.3 + 7.1));
  float n = mix(na, nb, fa);
  // fine concentric filaments, phase-warped by the coarse field; faded out
  // when small so they never alias
  float fine = 0.5 + 0.5*sin(lr*K*3.1 + n*7.0 + vy*0.6);
  fine = mix(1.0, 0.35 + 0.9*fine*fine, 0.85*uDetail);
  float fil = smoothstep(0.36, 0.78, n);
  fil *= fil*fine;
  float inner = smoothstep(uInner*0.8, uInner*1.3, r);
  float outer = smoothstep(uOuter, uOuter*0.5, r);
  float dens = vert*inner*outer*pow(uInner/r, 0.9)*(0.07 + 1.6*fil*uTurb + (1.-uTurb)*0.6);
  // temperature: hot inside, cooling out; strands run hotter than the gaps
  float temp = 1.3*pow(uInner/r, 0.75)*(0.7 + 0.55*fil);
  // mild Doppler beaming + gravitational redshift
  vec3 vdir = normalize(vec3(-p.z, 0., p.x));
  float v = min(sqrt(0.5/max(r-1.,0.2)), 0.6);
  float D = 1.0/(inversesqrt(1.-v*v)*(1.0 - v*dot(vdir, -rayDir)));
  float g = D*sqrt(max(1.0 - 1.0/r, 0.0));
  vec3 em = ramp(temp*mix(0.8, 1.1, clamp(g-0.5, 0., 1.)))*min(pow(g, 2.0), 2.5);
  return vec4(em, dens);
}

vec3 jetEmit(vec3 p, float t){
  float y = abs(p.y);
  float rho = length(p.xz);
  float width = 0.10 + 0.035*y;
  float core = exp(-pow(rho/width, 2.)) * exp(-y/9.) * smoothstep(1.2, 3.0, y);
  float n = fbm(vec3(p.xz*2.0, y*0.7 - t*3.0));
  float knots = pow(n, 3.0)*3.0;                // bright blobs travelling outward
  return vec3(0.62,0.38,1.0)*core*(0.15 + knots)*uJets*0.30*(0.6+0.8*uLevel);
}

mat3 lookAt(vec3 ro, vec3 ta){
  vec3 f = normalize(ta-ro), r = normalize(cross(vec3(0,1,0), f)), u = cross(f, r);
  return mat3(r,u,f);
}

void main(){
  vec2 uv = (gl_FragCoord.xy - 0.5*uRes)/(uFrame > 0.5 ? uRes.x : min(uRes.x, uRes.y));
  float t = uTime;
  // camera: slight elevation above the disk; optional slow orbit/bob
  float az = 0.35 + uOrbit*t*0.035;
  float el = uIncl + uOrbit*0.06*sin(t*0.07);
  vec3 ro = uDist*vec3(cos(el)*sin(az), sin(el), -cos(el)*cos(az));
  mat3 cam = lookAt(ro, vec3(0.));
  vec3 rd = cam*normalize(vec3(uv, 1.55*uZoom));

  vec3 pos = ro, vel = rd;
  vec3 hv = cross(pos, vel); float h2 = dot(hv, hv);
  vec3 col = vec3(0.); float trans = 1.0;
  bool captured = false;
  // interleaved-gradient noise: a fixed per-pixel offset for the first
  // in-volume step, so step boundaries don't line up into stripes
  float jit = 0.55 + 0.45*fract(52.9829189*fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715))));
  bool entered = false, crossed = false, passed = false;
  float bImp = length(cross(ro, rd));
  int steps = (uDisk > 2.5 && bImp > uOuter*1.08) ? 0 : uSteps;   // misses everything: pure black
  // Volume mode has no sky to lens: begin the march on a sphere just outside
  // the disk (straight flight until there bends the ray < 1°) and stop once
  // the ray is clear of it again. ~half the steps per pixel.
  float escR = uDist*2.2;
  if (uDisk > 2.5) {
    float R = uOuter*1.6; escR = R*1.05;
    float bb = dot(pos, vel), cc = dot(pos, pos) - R*R, disc = bb*bb - cc;
    if (disc > 0. && cc > 0.) pos += vel*max(0., -bb - sqrt(disc));
  }
  for (int i=0;i<400;i++){
    if (i >= steps) break;
    float r2 = dot(pos,pos); float r = sqrt(r2);
    if (r < 1.0) { captured = true; break; }
    if (r > escR && dot(pos, vel) > 0.) break;
    float dt = 0.07*r;
    bool inVol = false;
    if (uDisk > 2.5) {
      float rx = length(pos.xz);
      inVol = rx < uOuter*1.05 && rx > uInner*0.7 && abs(pos.y) < 3.2*(uThick*rx + 0.06);
      if (inVol) dt = min(dt, max(0.05, 0.05*rx));
      if (inVol && !entered) { entered = true; dt *= jit; }   // dither: banding -> fine grain
    }
    bool nearDisk = uDisk > 1.5 && uDisk < 2.5 && abs(pos.y) < uThick*r*3.0 + 0.3 && r < uOuter*1.1;
    if (nearDisk) dt = min(dt, max(0.16, 0.035*r));
    if (uJets > 0. && length(pos.xz) < 1.5 + 0.12*abs(pos.y) && abs(pos.y) < 30.) dt = min(dt, 0.35);
    vec3 acc = -1.5*h2*pos/(r2*r2*r);
    vec3 prev = pos;
    vel += acc*dt; pos += vel*dt;
    vec3 dir = normalize(vel);
    if (uDisk > 2.5) {
      if (prev.y*pos.y < 0.) crossed = true;
      if (crossed && !inVol) passed = true;      // went through the disk and out the far side
    }
    if (inVol && !(passed && uUnder < 0.5)) {    // filamentary volume (optionally without the lensed underside)
      vec4 d = diskVol(pos, dir, t);
      if (d.a > 0.) {
        float a = d.a*dt;
        col += trans*d.rgb*a*uDiskBright*(0.6 + 0.5*uLevel)*uGain;
        trans *= exp(-a*uAbsorb);
      }
    }
    if (uDisk > 0.5 && uDisk < 2.5) {            // disk surface: plane crossing (detail)
      if (prev.y*pos.y < 0.) {
        vec3 p = mix(prev, pos, prev.y/(prev.y - pos.y));
        float rr = length(p.xz);
        if (rr > uInner*0.92 && rr < uOuter) {
          vec3 e = diskEmit(p, dir, t);
          col += trans*e*(uDisk > 1.5 ? 0.8 : 1.0);
          trans *= 1.0 - clamp(0.55*smoothstep(uOuter, uInner, rr), 0., 0.9);
        }
      }
    }
    if (nearDisk) {                              // volumetric haze around it
      float rr = length(pos.xz);
      // long-tail mode: the haze stops thickening past r≈8 and thins toward
      // the tips, so the tails taper to points instead of ending blunt
      float H = uFall > 0. ? uThick*min(rr, 8.0)*(1.0 - 0.7*smoothstep(uOuter*0.35, uOuter, rr))
                           : uThick*rr;
      float dens = exp(-pow(pos.y/max(H,1e-3), 2.));
      if (dens > 0.01) {
        vec3 e = diskEmit(pos, dir, t);
        float a = dens*dt*0.8;
        col += trans*e*a*0.35;
        trans *= exp(-a*0.55*smoothstep(uOuter, uInner, rr));
      }
    }
    if (uJets > 0.) col += trans*jetEmit(pos, t)*dt;
    if (trans < 0.02) break;
  }
  if (!captured) col += trans*sky(normalize(vel));
  // photon-ring glow from the impact parameter b (critical b = 3√3/2 rs):
  // exact per pixel, so the ring is smooth rather than step-sampled
  float b = length(cross(ro, rd));
  float ring = b > 2.598 ? exp(-pow((b - 2.598)*9.0, 2.)) : exp(-pow((2.598 - b)*30.0, 2.))*0.4;
  if (uUnder < 0.5) ring *= smoothstep(-0.012, 0.006, uv.y);   // keep only the upper arc
  col += mix(uMid, uHot, 0.6)*ring*uRing*(0.7 + 0.6*uLevel)*mix(1.8, 1.0, uDetail)*uGain;
  // never let a NaN/inf reach the mip chain: one bad pixel would bleed
  // through every bloom level
  if (any(isnan(col)) || any(isinf(col))) col = vec3(0.);
  frag = vec4(clamp(col, 0., 40.), 1.0);
}`;

// ---------------------------------------------------------------- post pass
const POST = `#version 300 es
precision highp float;
in vec2 vUv; out vec4 frag;
uniform sampler2D uScene; uniform vec2 uRes; uniform float uTime;
uniform float uBloom, uGrain, uCA, uStreak, uVignette, uExposure, uMaxLod, uDetail, uAlpha, uBase;
uniform vec2 uTex;   // scene texture size (lod 0)
// 4-tap tent at a given lod: hides the blockiness of low mip levels
vec3 soft(float lod){
  lod = min(lod, uMaxLod);
  vec2 px = exp2(lod)/uTex;
  return 0.25*(textureLod(uScene, vUv + px*vec2(-.75,-.75), lod).rgb + textureLod(uScene, vUv + px*vec2(.75,-.75), lod).rgb
             + textureLod(uScene, vUv + px*vec2(-.75, .75), lod).rgb + textureLod(uScene, vUv + px*vec2(.75, .75), lod).rgb);
}
vec3 aces(vec3 x){ return clamp((x*(2.51*x+.03))/(x*(2.43*x+.59)+.14), 0., 1.); }
float h12(vec2 p){ return fract(sin(dot(p, vec2(12.9898,78.233)))*43758.5453); }
void main(){
  vec2 uv = vUv;
  vec2 c = uv - .5;
  vec3 col;
  if (uCA*uDetail > 0.) {
    vec2 o = c*0.012*uCA*uDetail;
    vec3 a = textureLod(uScene, uv+o, uBase).rgb, m = textureLod(uScene, uv, uBase).rgb, z = textureLod(uScene, uv-o, uBase).rgb;
    col = vec3(a.r, (a.g + m.g + z.g)/3., z.b);
  } else if (uTex.x < uRes.x*0.99) {
    // traced below output size: a half-texel tent hides the upscale's stair-steps
    vec2 px = 0.5/uTex;
    col = 0.25*(texture(uScene, uv + px*vec2(-1,-1)).rgb + texture(uScene, uv + px*vec2(1,-1)).rgb
              + texture(uScene, uv + px*vec2(-1, 1)).rgb + texture(uScene, uv + px*vec2(1, 1)).rgb);
  } else col = textureLod(uScene, uv, uBase).rgb;   // uBase > 0: supersampled → box-downsampled
  vec3 b = soft(uBase + 1.5)*0.30 + soft(uBase + 2.5)*0.30 + soft(uBase + 3.5)*0.25 + soft(uBase + 4.5)*0.20;
  col += b*uBloom*0.9*mix(0.3, 1.0, uDetail);   // small canvases: bloom would fill the box
  if (uStreak > 0.) {
    vec3 s = vec3(0.);
    for (int i=-6;i<=6;i++){
      float fi = float(i);
      s += textureLod(uScene, uv + vec2(fi*0.035, 0.), min(3., uMaxLod)).rgb*exp(-abs(fi)*0.35);
    }
    col += s*vec3(0.55,0.4,1.0)*0.06*uStreak;
  }
  col = max(col, 0.)*uExposure;
  col = aces(col);
  col *= 1.0 - uVignette*0.55*dot(c,c)*2.2;
  float lum = dot(col, vec3(.3,.5,.2));
  col += (h12(uv*uRes + fract(uTime)*91.) - .5)*uGrain*uDetail*smoothstep(0.02, 0.25, lum);
  col = pow(max(col, 0.), vec3(1./2.2));
  // keep the black truly black: crush the floor a touch
  col = max(col - 0.012, 0.)*1.012;
  // fade to black before the canvas edge: no visible box at any size/aspect
  vec2 e = abs(uv - .5);
  float f0 = mix(.30, .43, uDetail);
  col *= smoothstep(.5, f0, e.x)*smoothstep(.5, f0 - .03, e.y);
  // transparent mode: premultiplied, so it adds light over a dark page
  float a = uAlpha > 0.5 ? clamp(max(col.r, max(col.g, col.b))*1.2, 0., 1.) : 1.;
  frag = vec4(col, a);
}`;

function compile(gl, type, src) {
  const s = gl.createShader(type);
  gl.shaderSource(s, src); gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
  return s;
}
function program(gl, fs) {
  const p = gl.createProgram();
  gl.attachShader(p, compile(gl, gl.VERTEX_SHADER, VERT));
  gl.attachShader(p, compile(gl, gl.FRAGMENT_SHADER, fs));
  gl.bindAttribLocation(p, 0, "aPos");
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
  const u = {}, n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS);
  for (let i = 0; i < n; i++) { const a = gl.getActiveUniform(p, i); u[a.name] = gl.getUniformLocation(p, a.name); }
  return { p, u };
}

// Scene pixels traced per frame. This is a ray tracer on what is usually the
// same (integrated) GPU that draws the desktop: keep it modest. Small
// canvases still supersample (cheap at that size); large ones trace at or
// below native and are upscaled through the (soft) bloom.
const PIXEL_BUDGET = 3.0e5;

// Per-state look. deep/mid/hot drive the emission ramp; spin = time
// multiplier; gain = overall brightness. Blended smoothly on setMode.
const MODES = {
  standby:     { fps: 20, spin: 1.0, gain: 0.9,  deep: [0.08, 0.01, 0.20], mid: [0.34, 0.10, 0.80], hot: [0.80, 0.72, 1.00] }, // deep violet, slow
  listening:   { spin: 1.4, gain: 1.15, deep: [0.17, 0.02, 0.20], mid: [0.66, 0.15, 0.78], hot: [1.00, 0.84, 0.97] }, // magenta-violet
  thinking:    { spin: 2.8, gain: 1.2,  deep: [0.05, 0.03, 0.26], mid: [0.27, 0.24, 0.98], hot: [0.80, 0.86, 1.00] }, // indigo, fast
  researching: { spin: 3.6, gain: 1.25, deep: [0.02, 0.07, 0.22], mid: [0.15, 0.45, 0.98], hot: [0.78, 0.96, 1.00] }, // electric blue, fastest
  speaking:    { spin: 1.8, gain: 1.35, deep: [0.16, 0.04, 0.24], mid: [0.72, 0.38, 0.96], hot: [1.00, 0.95, 1.00] }, // bright rose-lavender
};
MODES.replying = MODES.speaking;

export function BlackHole(host, { variant = "nexus", size = 300, mode = "standby",
                                  fps = 30, fill = false, transparent = false, still = false } = {}) {
  const cfg = VARIANTS[variant] || VARIANTS.nexus;
  const el = document.createElement("div");
  el.className = "blackhole";
  el.dataset.variant = variant;
  el.style.cssText = fill ? "position:absolute;inset:0;" :
    `width:${size}px;height:${size}px;position:relative;`;
  // Transparent mode: alpha follows brightness, so only the disk adds light
  // and there is no dark rectangle. That makes the shadow see-through too, so
  // an opaque "event horizon" disc sits under the canvas, sized to the
  // rendered shadow (width-framed nexus; adapt() zooms it at small sizes).
  // Whatever passes behind Nexus then vanishes into a hole, not at an edge.
  const horizon = transparent && cfg.frame ? document.createElement("div") : null;
  if (horizon) {
    horizon.className = "bh-horizon";
    horizon.style.cssText = "position:absolute;left:50%;top:50%;width:21%;aspect-ratio:1.55;translate:-50% -50%;" +
      "border-radius:50%;background:radial-gradient(closest-side,#000 70%,rgba(0,0,0,.85) 82%,transparent);pointer-events:none;";
    el.appendChild(horizon);
  }
  const canvas = document.createElement("canvas");
  canvas.style.cssText = "width:100%;height:100%;display:block;position:relative;";
  el.appendChild(canvas);
  host.appendChild(el);

  const gl = canvas.getContext("webgl2", { antialias: false, alpha: transparent,
    premultipliedAlpha: true, powerPreference: "low-power" });
  if (!gl) {
    el.innerHTML = '<div style="width:100%;height:100%;border-radius:50%;background:radial-gradient(circle,#000 38%,#2a0b52 45%,#000 70%)"></div>';
    return { setMode() {}, setLevel() {}, el, destroy: () => el.remove() };
  }
  const floatOK = !!gl.getExtension("EXT_color_buffer_float");
  const scene = program(gl, SCENE), post = program(gl, POST);
  const vbo = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

  let tex = null, fbo = null, iw = 0, ih = 0, maxLod = 0;
  const look = { detail: 1, zoom: 1, scale: cfg.scale, base: 0 };
  // Size adaptation, from the element's CSS size: small → zoom in on the
  // nexus, calm the turbulence, render at full resolution (cheap when small);
  // large → full detail at the variant's reduced internal scale (GPU budget).
  const smooth = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };
  function adapt(cssW, cssH) {
    // width-framed variants judge size by width (a 480×120 banner is "large");
    // the others by the short side
    const m = cfg.frame ? cssW : Math.min(cssW, cssH);
    look.detail = smooth(60, 360, m);
    look.zoom = 1 + ((cfg.zoomSmall || 1) - 1) * (1 - smooth(40, 220, m));
    look.scale = Math.min(1, Math.max(cfg.scale, cfg.scale * 600 / Math.max(m, 1)));
    if (horizon) horizon.style.width = `${(21 * look.zoom).toFixed(1)}%`;
  }
  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    adapt(el.clientWidth, el.clientHeight);
    const w = Math.max(2, Math.round(el.clientWidth * dpr)), h = Math.max(2, Math.round(el.clientHeight * dpr));
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    // full resolution within a pixel budget; supersample up to 2× when small.
    // Old variants keep their reduced cfg.scale (they're heavier).
    const ss = cfg.scale >= 1
      ? Math.min(2, Math.max(0.75, Math.sqrt(PIXEL_BUDGET / (w * h)) * quality))
      : look.scale * quality;
    look.base = Math.max(0, Math.log2(ss));
    const sw = Math.max(2, Math.round(w * ss)), sh = Math.max(2, Math.round(h * ss));
    if (sw === iw && sh === ih) return;
    iw = sw; ih = sh;
    if (tex) gl.deleteTexture(tex);
    if (fbo) gl.deleteFramebuffer(fbo);
    tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    maxLod = Math.floor(Math.log2(Math.max(iw, ih)));
    gl.texStorage2D(gl.TEXTURE_2D, maxLod + 1, floatOK ? gl.RGBA16F : gl.RGBA8, iw, ih);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    fbo = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
  }

  const M0 = MODES[mode] || MODES.standby;
  const state = { mode, level: mode === "listening" ? 1 : 0.32, spin: M0.spin, target: M0 };
  const cur = { gain: M0.gain, deep: [...M0.deep], mid: [...M0.mid], hot: [...M0.hot] };
  let spinNow = state.spin, levelNow = state.level, simT = 0, last = 0, raf = 0, visible = true;
  // Dynamic resolution: if frames arrive late (GPU saturated), trace fewer
  // pixels; creep back up when there is headroom. Quantised so the FBO is
  // not reallocated every frame.
  let quality = 1, slow = 0, fast = 0, sizeDirty = true, sizedAt = -1;
  function governor(dtMs, rate) {
    const target = 1000 / rate;
    if (dtMs > target * 1.6) { slow++; fast = 0; } else if (dtMs < target * 1.15) { fast++; slow = Math.max(0, slow - 1); }
    if (slow >= 8 && quality > 0.5) { quality = Math.max(0.5, quality - 0.125); slow = 0; }
    if (fast >= rate * 4 && quality < 1) { quality = Math.min(1, quality + 0.125); fast = 0; }
  }
  const lerp3 = (a, b, k) => { for (let i = 0; i < 3; i++) a[i] += (b[i] - a[i]) * k; };
  const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

  function draw(now) {
    raf = requestAnimationFrame(draw);
    if (!visible || document.hidden) { last = 0; return; }
    const rate = Math.min(fps, state.target.fps || fps);   // slow idle swirl: fewer frames
    if (now - last < 1000 / rate - 1) return;
    if (last) governor(now - last, rate);
    const dt = last ? Math.min((now - last) / 1000, 0.1) : 0;
    if (still) { cancelAnimationFrame(raf); raf = 0; }   // one frame, then rest
    last = now;
    spinNow += (state.spin - spinNow) * Math.min(1, dt * 2);
    levelNow += (state.level - levelNow) * Math.min(1, dt * 4);
    const kc = Math.min(1, dt * 2.5), T = state.target;       // ~0.6 s colour blend
    lerp3(cur.deep, T.deep, kc); lerp3(cur.mid, T.mid, kc); lerp3(cur.hot, T.hot, kc);
    cur.gain += (T.gain - cur.gain) * kc;
    simT += reduced ? 0 : dt * spinNow;
    // read the element's size only when it changed (ResizeObserver) or the
    // governor moved the quality: a clientWidth read every frame forces a
    // synchronous layout, which stalled frames while panels animated
    if (sizeDirty || !ro || quality !== sizedAt) { resize(); sizeDirty = false; sizedAt = quality; }
    // scene → fbo
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
    gl.viewport(0, 0, iw, ih);
    gl.useProgram(scene.p);
    const u = scene.u;
    gl.uniform2f(u.uRes, iw, ih);
    gl.uniform1f(u.uTime, simT + 40.0);
    gl.uniform1f(u.uLevel, levelNow);
    gl.uniform1f(u.uSpin, 1.0);
    for (const [k, name] of [["disk", "uDisk"], ["diskBright", "uDiskBright"], ["inner", "uInner"],
      ["outer", "uOuter"], ["turb", "uTurb"], ["thick", "uThick"], ["jets", "uJets"], ["stars", "uStars"],
      ["nebula", "uNebula"], ["ring", "uRing"], ["spots", "uSpots"], ["shock", "uShock"],
      ["orbit", "uOrbit"], ["incl", "uIncl"], ["dist", "uDist"], ["fall", "uFall"],
      ["frame", "uFrame"]]) gl.uniform1f(u[name], cfg[k] || 0);
    gl.uniform1f(u.uZoom, look.zoom);
    gl.uniform1f(u.uFreq, cfg.freq || 12);
    gl.uniform1f(u.uAbsorb, cfg.absorb || 0);
    gl.uniform1f(u.uUnder, cfg.under ?? 1);
    gl.uniform1f(u.uGain, cur.gain);
    gl.uniform3fv(u.uDeep, cur.deep); gl.uniform3fv(u.uMid, cur.mid); gl.uniform3fv(u.uHot, cur.hot);
    gl.uniform1f(u.uDetail, look.detail);
    gl.uniform1i(u.uSteps, cfg.steps);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.generateMipmap(gl.TEXTURE_2D);
    // post → canvas
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.useProgram(post.p);
    const q = post.u;
    gl.uniform1i(q.uScene, 0);
    gl.uniform2f(q.uRes, canvas.width, canvas.height);
    gl.uniform1f(q.uTime, now / 1000);
    gl.uniform1f(q.uBloom, cfg.bloom); gl.uniform1f(q.uGrain, cfg.grain);
    gl.uniform1f(q.uCA, cfg.ca); gl.uniform1f(q.uStreak, cfg.streak);
    gl.uniform1f(q.uVignette, cfg.vignette); gl.uniform1f(q.uExposure, cfg.exposure);
    gl.uniform1f(q.uMaxLod, maxLod);
    gl.uniform1f(q.uDetail, look.detail);
    gl.uniform1f(q.uBase, look.base);
    gl.uniform2f(q.uTex, iw, ih);
    gl.uniform1f(q.uAlpha, transparent ? 1 : 0);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  const io = "IntersectionObserver" in window
    ? new IntersectionObserver(([e]) => { visible = e.isIntersecting; }) : null;
  io?.observe(el);
  const ro = "ResizeObserver" in window ? new ResizeObserver(() => { sizeDirty = true; if (still && !raf) raf = requestAnimationFrame(draw); }) : null;
  ro?.observe(el);
  raf = requestAnimationFrame(draw);

  return {
    el,
    setMode(m) {
      const M = MODES[m] || MODES.standby;
      state.mode = m; state.spin = M.spin; state.target = M; el.dataset.mode = m;
      if (still) {                       // no animation to blend over: snap and redraw once
        cur.gain = M.gain; cur.deep = [...M.deep]; cur.mid = [...M.mid]; cur.hot = [...M.hot];
        if (!raf) raf = requestAnimationFrame(draw);
      }
    },
    setLevel(v) { state.level = Math.max(0, Math.min(1, v)); },
    destroy() { cancelAnimationFrame(raf); io?.disconnect(); ro?.disconnect(); gl.getExtension("WEBGL_lose_context")?.loseContext(); el.remove(); },
  };
}
