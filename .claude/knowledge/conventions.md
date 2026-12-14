# Conventions

- **Package name is `io_assistant`** — never `io` (stdlib clash). The CLI
  command is `io` (`[project.scripts] io = "io_assistant.cli:app"`, Typer).
- **Everything runs through `uv run`** — `uv run pytest`, `uv run alembic`,
  `uv run io ...`. Python 3.11+, `uv` for env and dependencies.
- **TDD always** — failing test first, watch it fail, minimal implementation,
  watch it pass, commit. See `rules/test-discipline.md`.
- **Never mock the database** — tests run against the real PostgreSQL named by
  `IO_TEST_DATABASE_URL` (database `io_test`). Backend model calls may be faked
  via a `FakeBackend` test double; persistence, resolver, and SQL layers never
  are.
- **One `config.toml`** for all settings; `.env` only for the database URL and
  (if used) the Anthropic credential.
- **Pytest markers `ollama` and `anthropic` are opt-in** — collected only when
  `IO_OLLAMA_TESTS=1` / `IO_ANTHROPIC_TESTS=1` respectively; default CI runs
  against a stub backend.
- **Schema changes are Alembic migrations only** (`rules/migrations.md`); no
  ad-hoc `ALTER`.
- **Repo layout** — one package per layer (`capture/`, `transcribe/`, `route/`,
  `extract/`, `resolve/`, `persist/`, `query/`, `respond/`, `backend/`,
  `service/`), `orchestrator.py`, `db/` (models + `migrations/`), `prompts/`
  (versioned), `frontend/` (vendored static assets).
- **The service binds `127.0.0.1` only**; the frontend references no external
  URLs — `tests/test_frontend_assets.py` enforces it. `io run` opens the
  pywebview window; `io serve` is headless (the client for the Plan 4 voice
  loop). See `knowledge/desktop-app.md`.

## UI look (user decision, 2026-12-13)
One theme on every screen: pitch black (`#000`) with violet accents (the Nexus
palette; tokens.css). No light theme, no theme switch. Fonts are bundled
locally (SIL OFL, `frontend/vendor/fonts/*-OFL.txt`), never fetched:
**Unbounded** (major — clock, titles, widget/section labels) and **Sora**
(minor — body text). The top bar carries no status text. Settings live behind
the **Account** button (bottom left) in a left-side panel with two tabs:
Settings and IO configuration. The configuration tab edits a whitelist
(`service/settings_edit.py: EDITABLE`) and writes the gitignored
config.local.toml; database URL, service host/token, OAuth secrets and update
repo are never UI-editable. Changes apply on the next launch. Widget rows grow
to fit their content (`minmax(124px, auto)`); only the to-do list scrolls.

**No system font anywhere** (`tests/test_frontend_fonts.py` guards it):
- Form controls don't inherit font by default (the browser gives them Arial /
  system-ui). `app.css` sets `button, input, textarea, select, option, optgroup,
  ::placeholder { font: inherit }`; a class rule with its own `font:` still wins.
- Never name `Inter`, `system-ui`, `sans-serif`, `monospace` or `Arial` in a
  `font:` rule or a JS template. Use the variables.
- Which font: uppercase tracked micro-labels (kickers, section/widget labels,
  counts, timers, tags) → `var(--font-heading)` (Unbounded, weight 500,
  8.5–9.5px), or the `.lbl` utility class. Mixed-case small metadata (dates,
  stats, places, breadcrumbs, progress lines) → `var(--font-body)` (Sora).
  `var(--font-mono)` only for literal code, file paths, file contents and commit
  subjects; the allowed selectors are listed in the test.
- The launch screen (`runner.waiting_html()`, an `html=` page) can't load `/app/`
  fonts, so it inlines `Sora-VF.ttf` as a base64 `data:` `@font-face` (~150 KB).
  Unbounded is left out to stay under Qt's 2 MB `setHtml` limit.

**Readable, calm type** (user, 2026-12-13: "not pixelated, not squished, each
text presents itself; content minimal"). One scale, guarded by
`test_type_is_large_enough_to_read`:
- Labels: Unbounded 500 **11px**, tracking `.08em` (wide fonts need little).
- Text: Sora **400** at 12 / 13 / 14 / 15.5px only; multi-line text at line-height
  ≥ 1.4. No weight under 400 below 20px. Light weights (200/300) are for display
  numerals only (clock, temperature).
- `:root { color-scheme: dark; accent-color: var(--color-accent) }` so native
  scrollbars and checkboxes match the theme.
- Minimal content: show one short human line, and put technical detail (raw
  errors, branch@sha, timestamps) in a `title` tooltip. Don't send the user to
  config files when the IO configuration tab can do it. Leave counts and meta out
  unless they help the user act.
