# Galaxy map (2026-12-13)

A 3D view of everything IO knows. Planets are groupings and their members orbit
as moons. Spec: `docs/superpowers/specs/2026-12-13-galaxy-map-design.md`.

## Data: `GET /galaxy` (`io_assistant/galaxy/build.py`)
- Deterministic Python only. `classify_person` uses regexes over link roles, notes
  and aliases, plus the domains of linked records. Precedence is
  family > work > friends > people.
- Records are placed in this order: collection → `occasions` (kind=event) →
  `work` (domain=job) → `domain:<domain|other>`. Each member is on exactly one
  planet.
- The 7 core planets are always returned. Collection and domain planets appear
  only when they have members.
- Planet ids: `family`, `friends`, `work`, `people`, `occasions`, `places`,
  `items`, `collection:<kind_slug>`, `domain:<slug>`.
- Members are capped at 400 per planet (most-linked first; `count` is the true
  total) and edges at 2000. A member id is `<etype>:<id>`.
- `planet_index(session)` is the cheap list (id, label, synonyms) the chat
  matcher uses.

## Themes (`io_assistant/galaxy/themes.py`)
- A theme is a surface preset (8), a palette (primary, secondary, accent),
  atmosphere (colour, density), rings (on, colour, tilt, width) and glow.
- `Theme` is strict and backs `PUT /galaxy/theme/{id}`. `clamp_patch` is
  lenient and backs model proposals. `default_theme(id)` is hand-tuned for the
  core planets and hash-derived (stable) for learned ones.
- `ThemeStore` keeps only overrides, in `[ui] galaxy_themes` (default
  `~/.local/share/io/galaxy.json`). It's not in the DB on purpose:
  presentation never syncs and needs no migration.

## Chat restyle (deterministic first)
- `galaxy/chat.py`: `theme_precheck` runs in `Orchestrator._handle_in_session`
  before the completion and web pre-checks.
- `match_planet` picks the planet. `keyword_patch` maps the words through
  tables (colours, preset synonyms, warmer/cooler, darker/lighter/vivid/muted/
  pastel, rings, glow, atmosphere, reset).
- **Only if the parser finds nothing**, the model gets one call,
  `backend.propose_theme` (`prompts/theme.txt`), and `clamp_patch` validates
  the result. The model may change `surface` only when the request is about
  the look.
- Replies are templates (`describe`). The card is `GalaxyThemeCard`
  (`models_domain.py`). Cards must be pydantic models, because the service
  calls `model_dump`.
- Combined decide mode also has a `theme_planet` capability (`actions/registry.py`).

## Frontend
- `frontend/galaxy/math.js` holds the pure, node-tested maths
  (`tests/test_frontend_galaxy.py`): layout, orbits, matrices, projection,
  picking, search, theme to shader values, fps policy and governor.
- `frontend/galaxy/renderer.js` is raw WebGL2. Planets are analytic
  ray-sphere impostors, drawn in two passes: opaque with `gl_FragDepth`, then
  an additive halo. Rings are instanced annuli. Moons are point sprites. Edges
  are lines, drawn only for the selection. There's one static starfield and a
  violet core.
- `frontend/views/galaxy.js` is the view. Entry points: the home ask-bar
  planet button, the Memory view's "Galaxy" button, and the `galaxy_theme`
  card's "Open galaxy" (`store.galaxyFocus`).
- `app.js` fires `io:galaxy-theme` for every `galaxy_theme` card, and an open
  view re-reads its themes and blends to the new colours. The view takes
  `ctx.onTurn`/`onProgress`/`onTurnError` while it's mounted and restores
  them on cleanup.
- Frame rate: 60 fps while dragging or flying, 30 for 1.5 s after input, 8
  when idle, and 0 under reduced motion unless something changed. It pauses
  when hidden or off-screen. Canvas pixels are ≤ 1.6 MP × governor quality
  (0.5–1).

## Measured GPU cost (Iris Xe, 1280×800 Qt WebEngine, 2026-12-13)
- Method: rc6 residency (`/sys/class/drm/card1/gt/gt0/rc6_residency_ms`),
  three alternating 12 s A/B runs in one window against the static Memory
  view.
- The machine was already ~45% busy from other work, so treat these as
  deltas: idle overview ≈ +0, focused planet idle ≈ +5 points, dragging ≈ +19
  points.
- Script: run a pywebview Qt window on the URL, call `ctx.goto('galaxy')`, and
  sample rc6.
