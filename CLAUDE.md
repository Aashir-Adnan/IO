# IO

Local-first, single-user AI assistant. See docs/superpowers/specs/2026-09-07-io-phase-1-design.md.

## First, every session

Read `.claude/state/session.md` to see what's in progress and which knowledge
files and skills are relevant.

## Prime directive

**Local-first.** IO runs on the user's machine and only ever runs local models:
the user's data is never sent to a third-party AI or model API (the Anthropic
backend was removed 2026-12-22; the phone's model calls go to the paired
desktop). The only non-local network calls are the opt-in ones listed in
`.claude/rules/local-first.md` (web search, update fetches, Drive sync, weather,
Gmail metadata, …). No telemetry, no analytics, no CDN assets, no bundled cloud
calls. Any other outbound connection to a non-local host is a bug.

## Memory scaffold

- `.claude/knowledge/` — architecture, data model, extraction, query pipeline, agent loop,
  local stack, model backends, conventions, galaxy map. Read the relevant file before working
  in that area.
- `.claude/rules/` — ENFORCED. local-first, llm-boundaries, test-discipline, session-per-task, discuss-first,
  migrations, resource-budget. These override default behavior.
- `.claude/skills/` — add-entity-type, add-query-capability, add-widget, frontend, run-local, people-faces,
  cut-release (installers + GitHub Releases; knowledge in `knowledge/packaging.md`).
- `.claude/state/` — backlog.md, completed.md, session.md. Update session.md when
  you start something; move finished items from backlog.md to completed.md (dated,
  newest first) at the end of a session with meaningful work.

## Running it

On Linux use `./dev.sh` (same verbs; `./dev.sh install` adds an "IO" app-menu
entry + `io-desktop`). On Windows, `.\dev.ps1 up` starts everything (Docker Postgres + Ollama check + migrate + the
`io` FastAPI service) **and opens the desktop window** — closing the window
shuts the stack down. `.\dev.ps1 serve` (or `up -NoWindow`) starts it headless
for tests/background use; `.\dev.ps1 down` stops it; `.\dev.ps1 test [args]`
runs the suite against `io_test`. IO is desktop-only — it never opens in a
browser; a second launch just surfaces the running window. See
`.claude/skills/run-local.md`.

## Conventions

- Package: `io_assistant` (never `io` — stdlib clash). CLI command: `io`.
- Everything runs through `uv run` (`uv run pytest`, `uv run alembic`, `uv run io`).
- TDD always. Never mock the database.
- Data model: one open-ended `records` table (`kind` / `domain` slugs coined by
  the model) plus entity tables `people`/`places`/`items`/`occasions`. New life
  domains are new `kind`/`domain` values, never a new table. Schema changes are
  Alembic migrations only.
