# Galaxy map — design (2026-12-13)

A 3D, interactive map of everything IO knows, drawn as a galaxy. Each **planet**
is a grouping (family, friends, work, other people, occasions & events, places,
items, every learned collection, every record domain). Its **members** (people,
places, records…) orbit it as moons. Every planet has its own theme (palette,
surface, atmosphere, rings, glow), and the user can change a theme from chat
("make the family planet warmer", "give places a desert look") as well as from
a small editor in the view.

## 1. Research: how to render it

Constraints: offline (assets vendored, `rules/local-first.md`), Qt WebEngine
(Chromium) on an Intel Iris Xe iGPU, ES modules with **no build step**
(`frontend/` is served as-is), and a GPU budget in the same league as the Nexus
(`blackhole.js`, about 5% iGPU busy at idle). Scale: tens of planets and
hundreds to a few thousand members.

| Option | Cost at 2–3k nodes | Picking / hover | Camera | Labels | LOD | Bundle | Licence | Fits `frontend/`? |
|---|---|---|---|---|---|---|---|---|
| **three.js** (vendored `three.module.min.js` + `OrbitControls`) | Fine with `InstancedMesh`/`Points`; one draw per batch | `Raycaster` (CPU; instanced needs care) | `OrbitControls`; fly-to is hand-written | CSS2DRenderer or sprites | manual | ~650–700 KB min for core, plus addons | MIT | Needs an **import map** for the bare `three` specifier that addons import; the r17x `three.core.js` split adds a second file to keep in step |
| **3d-force-graph / three-forcegraph** | One `Object3D` per node by default (`nodeThreeObject`), so per-node cost grows; physics runs every frame until cooled | built in | built in, incl. fly-to | built in (sprite text) | none | three.js + d3-force-3d + kapsule + its own code (> 1 MB) | MIT | Ships as UMD/ESM bundles; ships its own physics we don't want (the layout is *semantic*, not force-driven) |
| **cosmos.gl** (GPU force graph) | Hundreds of thousands of points | yes | 2D only | – | – | medium | MIT | 2D; wrong shape |
| **Raw WebGL2, like the Nexus** | 1 draw for all planets (analytic ray–sphere impostors), 1 instanced draw for all members, 1 for rings, 1 for edges | CPU: project ≤ a few thousand points per pointer event (< 0.2 ms) | ~120 lines: spherical orbit + damped fly-to | HTML overlay for planets + hovered/selected member | natural: impostor detail scales with pixel size; member labels only near focus | **0 KB** of dependencies (~900 lines of our own) | ours | Plain ES modules, no import map, same patterns as `blackhole.js` (governor, idle cap, visibility, reduced motion) |

What the research says: three.js's manual recommends a build tool and warns
that without one, an import map has to be kept in step with every dependency;
since r17x `three.module.js` itself imports `three.core.js`. 3d-force-graph
uses three.js + d3-force-3d/ngraph physics and builds one three.js object per
node, which is the usual cost driver at scale, and its open issues discuss
hiding distant nodes for speed. Sphere impostors, using analytic ray–sphere
intersection rather than marching, are the cheap way to get pixel-perfect
spheres; on weak GPUs the per-pixel work, not the draw count, is what costs.
That points at analytic impostors with a modest pixel budget.

**Choice: raw WebGL2 (option 4).** Reasons:
- The galaxy is not a force graph. Positions are deterministic: planets on a
  flat spiral, members on orbits. A physics library would be dead weight that
  keeps the GPU and CPU busy.
- Every planet needs a *procedural, themeable* surface (gas bands, desert
  dunes, ice, lava cracks…). In three.js that means a custom `ShaderMaterial`
  anyway, so most of what three.js adds would go unused.
- We already own and measured this kind of renderer (`blackhole.js`): its
  dynamic-resolution governor, idle fps cap, `IntersectionObserver` pause and
  reduced-motion still frame carry straight over.
- Zero vendored bytes, no import map, no licence file to track.

Trade-off accepted: we write our own camera and picking (small, testable),
and we give up three.js's ecosystem. If the view later needs meshes, GLTF or
post-processing chains, revisit three.js (vendored under `frontend/vendor/three/`
with its MIT `LICENSE`, loaded through an import map in `index.html`).

### Rendering plan
- **Planets:** one instanced quad per planet; the fragment shader intersects
  a ray with the sphere analytically, lights it from the galaxy core, and
  shades the surface from a per-instance preset id + 3 palette colours + a
  seed (cheap 3D value noise, 3 octaves max). Atmosphere = a rim term inside
  the quad, which is padded by the atmosphere thickness. Glow = an additive
  halo term outside the disk.
- **Rings:** one instanced quad per ringed planet in the ring plane, an
  annulus with banding, depth-tested against the planet (written via
  `gl_FragDepth` for the planet impostors so rings pass behind correctly).
- **Members:** one instanced draw of round point sprites (size by weight,
  colour from the planet's accent). Positions are computed in JS each frame
  from orbit parameters (cheap at a few thousand) and uploaded as one buffer.
- **Edges** (record ↔ person, etc.): `LINES`, drawn only for the selected
  planet or hovered member, so the idle frame never pays for them.
- **Background:** a static starfield (one points draw) and a faint core glow.
- **Labels:** HTML elements positioned from the projected planet centres;
  member labels only for the hovered/selected member and, when a planet is
  focused, its nearest few members. No text in WebGL.
- **LOD:** impostor shading cost already scales with on-screen pixels; noise
  octaves drop to 1 when a planet is under ~24 px; members of unfocused
  planets render as 1–2 px dust; labels only near focus.
- **Budget:** render at ≤ 1× DPR and a pixel budget, then a dynamic-resolution
  governor (the `blackhole.js` one) drops the internal scale when frames run
  late. 30 fps while the camera moves or the pointer is active, **8 fps when
  idle** (slow orbits keep moving), 0 fps (a still) under
  `prefers-reduced-motion`, paused when hidden or off-screen.
- **Picking:** on pointer move (throttled to the frame), project planet
  centres and member positions with the same matrices; nearest within radius
  wins (planets by projected radius, members by a 10 px radius). Pure maths
  lives in `frontend/galaxy/math.js` and is node-tested.
- **Camera:** spherical orbit around a target (drag = orbit, wheel = zoom,
  right-drag/shift-drag = pan), damped; **fly-to** eases target + distance to
  the planet over ~0.9 s (instant with reduced motion).

## 2. Data: `GET /galaxy`

Read-only and deterministic, built in Python (`io_assistant/galaxy/build.py`)
from the DB. The model is never involved in grouping
(`rules/llm-boundaries.md`).

Planets (only those with members are returned, except the core three):

| id | label | members |
|---|---|---|
| `family` | Family | people classified family |
| `friends` | Friends | people classified friends |
| `work` | Work | people classified work + records with `domain = job` |
| `people` | People | everyone else |
| `occasions` | Occasions & events | `occasions` + records with `kind = event` |
| `places` | Places | `places` |
| `items` | Items | `items` |
| `collection:<kind_slug>` | the collection's name | records of that kind |
| `domain:<slug>` | the domain, title-cased | remaining records of that domain (`other`/null → `domain:other`) |

Each record lands on exactly one planet, in this order: collection → event →
job → its domain. Each person on exactly one relation planet.

**Person classification** (`classify_person`) uses only stored text: link roles
(`record_people.role`, `occasion_people.role`), `people.notes`, `aliases`, and
the domains of linked records. Precedence family > work > friends > people.
Family words: mom, mum, mother, dad, father, parent, sister, brother, sibling,
wife, husband, spouse, son, daughter, aunt, uncle, cousin, grandma, grandpa,
grandmother, grandfather, nephew, niece, in-law, fiancé(e)… Work words:
colleague, coworker, boss, manager, client, teammate, employee, intern, report,
mentor at work… or a majority of linked records in `job`. Friends: friend,
buddy, roommate, classmate, best friend… or a linked `social` record.

Response:
```json
{ "planets": [ { "id": "family", "label": "Family", "kind": "relation",
                 "count": 12, "members": [ {"id": "person:3", "etype": "person",
                 "eid": 3, "label": "Ammi", "sub": "mother", "weight": 5} ],
                 "theme": { …resolved theme… } } ],
  "edges": [ ["person:3", "record:41"] ],
  "presets": ["rocky", "gas", …], "total": 412 }
```
Members are capped at 400 per planet (most-linked first; `count` keeps the
true total) and edges at 2000, so the payload and the frame stay bounded
however large memory grows. Member `etype` ∈ person/place/item/occasion opens
the existing `GET /entity/{etype}/{id}` panel; `record` members show their
title/body/date from the payload.

## 3. Theme model

```json
{ "surface": "gas",               // whitelist: rocky gas ice desert ocean lava crystal verdant
  "palette": {"primary": "#6d4aff", "secondary": "#2a1a6e", "accent": "#c9b8ff"},
  "atmosphere": {"color": "#8f7bff", "density": 0.5},   // 0..1
  "rings": {"enabled": true, "color": "#b9a8ff", "tilt": 18, "width": 0.5},  // tilt −60..60°, width 0.1..1
  "glow": 0.4 }                                          // 0..1
```
- `io_assistant/galaxy/themes.py`: pydantic `Theme` (strict, for the PUT
  route), `clamp_patch(raw)` (lenient: drops unknown keys, coerces colour
  names/`#abc`/`rgb()` to `#rrggbb`, clamps numbers, rejects unknown
  presets), `apply_patch(theme, patch)`, and `default_theme(planet_id)`:
  hand-tuned for the core planets, a stable hash-derived palette for
  collections and domains, so a new planet gets a consistent look without
  storing anything.
- **Persistence: a local JSON file**, `[ui] galaxy_themes`
  (default `~/.local/share/io/galaxy.json`), written atomically, like
  `widgets.json` (`widgets/store.py`). Only overrides are stored. Why not the
  DB: a theme is presentation, not life memory. It must not sync to Drive
  (`rules/local-first.md` §8 lists exactly what syncs), it needs no query, no
  join, no embedding, and a migration for a cosmetic preference would be
  disproportionate. The phone app reads it through the same service, so it
  isn't device-split in practice. Corrupt/missing file ⇒ defaults.
- Routes: `GET /galaxy` (resolved themes inline), `PUT /galaxy/theme/{id}`
  (strict `Theme`), `DELETE /galaxy/theme/{id}` (reset to default).

## 4. Changing a theme through IO (chat)

The model may only **propose** values. Python decides the target planet,
validates, clamps and writes.

1. **Routing, no model.** `galaxy/chat.py::theme_precheck(text)`: the turn
   mentions a planet/galaxy (or a known planet label with "look/theme/colour/
   rings/glow") together with a style verb or adjective (make, turn, give,
   change, set, colour, warmer, cooler, brighter, rings, glow, look, theme…)
   and is not a question. Runs in `Orchestrator._handle_in_session` before
   planning, like the web and completion pre-checks, so it works in split
   mode (the local default, which has no action steps). In combined mode the
   decide prompt also gets a `theme_planet` capability (`actions/registry.py`),
   dispatched to the same handler.
2. **Target, deterministic.** `match_planet(text, planets)` scores planet
   labels, ids and synonyms ("family", "my family", "places", "work", a
   collection's name/synonyms, a domain) against the utterance. No match ⇒
   IO asks which planet, listing them. The galaxy view rewrites "this
   planet" to the selected planet's label before sending.
3. **Proposal, model (planning role).** `backend.propose_theme(request,
   planet_label, current_theme, presets)` returns a JSON patch. Prompt:
   `prompts/theme.txt`. `FakeBackend.set_theme` in tests.
4. **Deterministic layer.** `keyword_patch(text, current)` understands colour
   names, preset words (desert/sand/dune → desert, ice/frozen → ice, fire →
   lava…), warmer/cooler (a hue shift computed in Python), brighter/dimmer
   glow, add/remove rings, reset. Explicit words win over the model's values,
   so "make it blue" is always blue even if a small model wanders.
5. `clamp_patch` → `apply_patch` → save → reply "Done — the Family planet
   is now warmer." plus a `galaxy_theme` card (swatch + "Open galaxy"). The
   frontend fires `io:galaxy-theme`, and an open galaxy view re-reads themes
   and blends to the new look.

Model failures (parse error, timeout) fall back to the keyword patch; if
that is empty too, IO says what it can change.

## 5. UI

- New view `galaxy` (`frontend/views/galaxy.js`), reached from a planet button
  in the home ask bar and from the Memory view header.
- Canvas fills the view; left: search field (filters members across planets,
  Enter flies to the first hit); right: a side panel for the selected planet
  (label, member count, members list, a compact theme editor: surface preset,
  primary colour, rings, glow, reset) or the selected member (the entity
  inspector for person/place/item/occasion; title/body/date for records).
- A small ask field at the bottom ("Ask IO to restyle…") sends a normal chat
  turn without leaving the view; replies show as a toast.
- Click planet → fly to it and list members. Click member → detail. Escape →
  back out one level (member → planet → overview → home).
- Reduced motion: no orbit animation, instant camera moves, a still frame
  re-rendered only on interaction.

## 6. Tests
- `tests/test_galaxy_build.py` (real DB): grouping, classification
  precedence, one planet per record, caps, edges.
- `tests/test_galaxy_themes.py`: validation, clamping, colour coercion,
  defaults stable, store round-trip/corrupt file.
- `tests/test_galaxy_chat.py`: precheck, planet matching, keyword patches,
  orchestrator flow with `FakeBackend` (model patch applied, explicit colour
  wins, model failure fallback, unknown planet asks).
- `tests/test_service_galaxy.py`: routes.
- `tests/test_frontend_galaxy.py` (node): layout maths, projection/picking,
  theme → shader uniforms mapping, search.

## 7. Measuring
GPU busy% from `/sys/class/drm/card1/gt/gt0/rc6_residency_ms` over a 20 s
window with the view open and idle, then while orbiting — same method as the
Nexus.
