# Skill: run IO locally

## Linux (the dev machine since 2026-12-12: Arch, Hyprland/Wayland)

`./dev.sh` is `dev.ps1`'s counterpart: `up` (DB + Ollama check + migrate +
window; closing the window stops the service and DB), `serve` (headless),
`down [--wipe]`, `restart`, `status`, `logs`, `app`, `listen`, `doctor`,
`test [args]` (exports `IO_TEST_DATABASE_URL`), `install` / `uninstall`.

**Startup/shutdown are concurrent** (`io_assistant/service/lifecycle.py`).
`io run` opens the window at once on a waiting screen (Nexus + the current
step, `runner.waiting_html`); the DB container + migrations, Ollama
(`bootstrap.ensure_ollama`, spawned with the light-profile env) and SearXNG
(only if web is on) start in parallel behind it, then the service, then the
window loads `/app/`. A DB failure is shown on that screen; Ollama/SearXNG
failures are non-fatal. Shutdown signals every background worker at once
against one 2 s deadline (`app.state.stoppers`, a single shutdown hook) — add
new workers with `stoppers.append(worker.stop)`, never their own hook.
Measured: window on screen ~1.2 s (was ~4.5 s cold), exit ~0.9 s after close
(worst ~3 s), `./dev.sh down` ~0.25 s.

`./dev.sh install` writes `~/.local/bin/io-desktop` (runs `uv run io run` from
this checkout, log in `.io-dev/desktop.log`) and
`~/.local/share/applications/io.desktop` ("IO" in the app launcher,
`StartupWMClass=io`). Like IO.exe: starts the DB container if it's down,
migrates, opens the window; a second launch surfaces the running one. No
frozen bundle on Linux — the launcher runs the checkout, so updates
("Update & restart" / git pull) apply directly.

Window backend: pywebview's Qt (`pywebview[qt]` wheels, Linux-only marker in
pyproject; no sudo, native Wayland). `runner._gui()` picks GTK only if system
PyGObject is importable. `runner._prepare_qt()` must import QtWebEngine
*before* creating the QApplication and keep a reference to it (both broke the
window once; `tests/test_runner_linux.py`). Ollama is the systemd service;
docker needs the user's `docker` group to be live (re-login after adding).

## Windows

Windows PowerShell 5.1 (no `pwsh`). Run from repo root. In a bash shell `uv` may
need `export PATH="$HOME/.local/bin:$PATH"` first.

## The one command: `dev.ps1`

`dev.ps1` at the repo root is the single on/off switch — it manages Docker
Postgres, checks/starts Ollama, migrates, and runs the `io` service.

```
.\dev.ps1 up          # Postgres + Ollama + migrate + io service, THEN the desktop
                      #   window; closing the window shuts the whole stack down
.\dev.ps1 serve       # ... headless (no window) — for tests / background use
.\dev.ps1 up -NoWindow # same as `serve`
.\dev.ps1 build       # generate the icon + PyInstaller one-dir bundle (dist\IO\IO.exe)
.\dev.ps1 install     # Desktop "IO" shortcut -> dist\IO\IO.exe (runs build if needed;
                      #   a second launch just brings the running window to the front)
.\dev.ps1 app         # open the desktop window (service must already be up)
.\dev.ps1 listen      # voice mode
.\dev.ps1 status      # what's running
.\dev.ps1 logs        # tail the service log
.\dev.ps1 test [...]  # run the suite against io_test (brings Postgres up first)
.\dev.ps1 doctor      # io doctor
.\dev.ps1 down        # stop the service + Postgres (data kept)
.\dev.ps1 down -Wipe  # ... and delete the DB volume
```

Runtime state (service PID + logs) lives in `.io-dev/` (gitignored). Ollama is
left running by `down` (it's a shared service). Credentials come from `.env`:
`ANTHROPIC_AUTH_TOKEN` for the cloud backend (not needed for
`[backend].provider = "local"`); `SONIOX_API_KEY` for real-time streaming STT
(`[voice].stt_provider = "soniox"` — otherwise the ask-bar mic uses local
Whisper batch).

The manual steps below are what `dev.ps1` automates.

## One-time setup

`scripts/setup.ps1` does all of this
(`powershell -ExecutionPolicy Bypass -File scripts\setup.ps1`). Prerequisites
installed by hand first: Docker Desktop (must be RUNNING) and Ollama.

The steps it runs:

```
# 1. uv (if missing)
irm https://astral.sh/uv/install.ps1 | iex        # then add $HOME\.local\bin to PATH

# 2. Ollama model (the embedder is built in: fastembed, no Ollama model)
ollama pull qwen3:4b-instruct-2507-q4_K_M

# 3. PostgreSQL 16 + pgvector via Docker (databases io and io_test, user/pw io/io, :5432)
docker compose up -d

# 4. enable pgvector in both databases
docker compose exec -T db psql -U io -d io      -c "CREATE EXTENSION IF NOT EXISTS vector;"
docker compose exec -T db psql -U io -d io_test -c "CREATE EXTENSION IF NOT EXISTS vector;"

# 5. .env
Copy-Item .env.example .env       # if missing
```

## Verify the environment

```
powershell -ExecutionPolicy Bypass -File scripts\check-env.ps1
```
Checks: `uv` on PATH, Docker daemon, Ollama reachable (http://localhost:11434),
both models pulled, both databases reachable, pgvector present in both.

## Migrate and run

```
uv run alembic upgrade head
uv run io repl                 # typed REPL
uv run io serve                # local FastAPI service, headless (127.0.0.1:8765)
uv run io run                  # service + desktop window (the normal way to use IO;
                               #   a 2nd `io run` just raises the existing window)
```

## Voice (Plan 4)

```
# one-time: download the default Piper voice (natural female US English)
uv run python -m piper.download_voices en_US-hfc_female-medium --data-dir $HOME\.local\share\io\piper

uv run io serve                # in one shell
uv run io listen               # in another — hotkey to talk, hear the answer
uv run io listen --passive     # hands-free VAD mode
```

## Frontend DOM smoke (opt-in)

```
uv run playwright install chromium          # one-time
$env:IO_UI_TESTS=1; uv run pytest -m ui -q   # Playwright headless against a stub server
```
Skips cleanly when `IO_UI_TESTS` is unset or playwright/chromium are absent.
Pure-JS frontend tests (markdown/typing/recorder) run in the normal suite via
`node` when it's on PATH.

## Files (Phase 2A)

Opt-in. In `config.toml`:
```
[files]
enabled = true
allowlist_roots = ["~/Documents", "~/Downloads"]
```
Then:
```
uv run io files add "C:\Users\me\Documents\Taxes"   # register + index
uv run io files search what does my lease say about pets
uv run io files list ; uv run io files status
```
Or by voice/text through the assistant: *"remember my Taxes folder"*,
*"what does my lease say about pets"*, *"open the folder called Hunza Trip"*
(→ in-app photo/video gallery; click an item, type or speak a caption to link
it to people / places). **Note:** when `[backend].provider` is not `local`,
file and caption text is sent to `api.anthropic.com` (embeddings stay local).

## Go / no-go

```
uv run io doctor
```
Checks Postgres, pgvector, the backend (Ollama model or Anthropic credential),
embeddings, faster-whisper, Piper + the voice model file, and VRAM headroom.
Exit 0 only when everything the current config needs is present.

## Ollama resource env vars

Set on the Ollama process (not IO): `OLLAMA_MAX_LOADED_MODELS=1`,
`OLLAMA_NUM_PARALLEL=1` — IO never runs two models concurrently. See
`rules/resource-budget.md`.


## Without Ollama

With `[backend] provider = "anthropic"` Ollama is optional: `dev.ps1 up` skips
it and `io doctor` reports the built-in embedder (see
`.claude/knowledge/model-backends.md`, "Embedder chain"). First use downloads
~520 MB once; run `uv run io doctor --fetch-embedder` to do it up front.
