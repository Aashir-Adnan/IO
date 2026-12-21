# Release installers (GitHub Releases)

Date: 2026-12-13 · Status: design, implemented for v0.1 (Linux verified locally,
Windows built in CI only)

## Goal

Someone who lands on the GitHub repo downloads one file for their OS, runs it,
and ends up with IO in their app menu. The installer walks them through every
step, says what it downloads (from where, and how big) and asks before it
installs any third-party software. Builds are made by GitHub Actions on a tag
push and attached to a Release. Installed builds update from Releases.

Rules that shape this: **local-first** (the installer may download at install
time from official sources and must say so; the app itself opens no new
sockets beyond the cases in `rules/local-first.md`), **deterministic first**
(the installer is scripts, no model calls), and the user's machine is theirs
(per-user installs, no admin unless a third-party installer needs it, and then
only after asking).

## What IO needs at runtime

| Piece | Today (source checkout) | Size (download) |
|---|---|---|
| Python 3.12 + ~130 wheels (Qt WebEngine on Linux, onnxruntime, ctranslate2, piper, av, ...) | `uv sync` | Linux ~470 MB, Windows ~200 MB, + Python ~30 MB |
| PostgreSQL 16 + pgvector | Docker container `pgvector/pgvector:pg16` | image ~680 MB unpacked (~250 MB pull) |
| Ollama + `qwen3:4b-instruct-2507-q4_K_M` | user-installed | Ollama ~1 GB (Windows) / ~1.5 GB with CUDA libs (Linux); model 2.5 GB |
| Built-in embedder (`nomic-embed-text-v1.5`, fastembed) | first use | ~520 MB |
| Piper voice `en_US-hfc_female-medium` | first `/voice` | ~61 MB |
| faster-whisper `base` / `large-v3-turbo` | first use | ~145 MB / ~1.6 GB |

Total for the default local setup: roughly 4.5–6 GB on disk.

## Decision 1 — how Python and the app ship: bundled `uv` + locked env

Options:

- **Frozen build (PyInstaller / Nuitka).** `packaging/io.spec` already builds a
  one-dir `IO.exe` (~350 MB). Pros: no Python on the target, one artifact.
  Cons: a full rebuild for every release and per OS in CI (Qt WebEngine on
  Linux makes a frozen Linux bundle ~700 MB and fragile across distros);
  antivirus false positives on unsigned PyInstaller exes are common; every
  update re-downloads everything; native hooks (webrtcvad, piper, ctranslate2)
  need constant care; Nuitka adds C compile time and similar issues.
- **Bundled `uv` + the app source + `uv.lock` (chosen).** The installer ships a
  pinned `uv` binary (~20 MB) and IO's source (~5 MB). At install time `uv sync
  --frozen --no-dev` downloads a standalone CPython 3.12 (python-build-standalone,
  from GitHub) and the exact locked wheels from PyPI into the install folder.
  Pros: tiny artifacts (a few MB + uv), bit-for-bit the same environment the
  tests run in, updates are "new source + `uv sync`" (only changed wheels
  download), same code path on every OS, no freezer quirks. Cons: install needs
  the network (it does anyway: models are GBs), and the first install takes a
  few minutes. Both downloads come from the official sources (PyPI, GitHub's
  python-build-standalone) and the installer names them.

The PyInstaller spec stays for `dev.ps1 build` but is not the release path.

## Decision 2 — PostgreSQL: Docker now, embedded next

Docker Desktop is a heavy ask (WSL2, admin, a reboot, ~2 GB, licence terms for
larger companies). Alternatives evaluated:

- **Portable PostgreSQL + pgvector.** EDB ships Windows binaries as a zip; but
  pgvector publishes no Windows binaries (you build it with MSVC), and on Linux
  the distro packages differ (Arch `postgresql` + `pgvector`, Debian needs the
  PGDG repo for `postgresql-16-pgvector`, Fedora `pgvector`). Doable but we would
  own a cross-platform Postgres build.
- **`pixeltable-pgserver` (PyPI).** A maintained wheel (v0.7.2) that bundles
  Postgres binaries *with pgvector* for Linux x86_64/aarch64, Windows x64/arm64
  and macOS, ~25–30 MB per wheel, Python 3.10–3.15. It runs `initdb` into a
  folder IO owns and starts a private server (Unix socket on POSIX, localhost
  TCP on Windows). It would arrive through `uv sync` like any dependency — no
  separate download, no Docker, no admin. **This is the recommended target.**
- **SQLite + sqlite-vec.** Rejected: the schema, `tsvector` full-text search,
  pgvector operators and every migration are Postgres.

**v0.1 ships with Docker** because that path is what IO's bootstrap, update
snapshots (`pg_dump` via the container) and tests already use, and it was the
only one verifiable here: evaluating `pixeltable-pgserver` on this machine was
blocked by the session's permission policy (installing a new package). The
installers check for Docker, explain it, and offer to install it (Linux: the
distro package with `sudo`, after asking; Windows: `winget install
Docker.DockerDesktop` after asking, or the download page).

**Next (backlog, own task):** `[database] engine = "docker" | "embedded" |
"external"`. `embedded` = `bootstrap.ensure_database` starts the pgserver
cluster in `~/.local/share/io/pgdata` and derives `database_url` from it; the
installers default to `embedded` and drop the Docker step entirely; `docker`
stays the dev default. Migration path for existing Docker users: `pg_dump` from
the container → restore into the embedded cluster, offered once by the
installer. Tests keep running against the Docker `io_test` (real DB either way).

## Decision 3 — Windows: Inno Setup wizard (`IO-<ver>-setup.exe`)

Inno Setup over NSIS: a modern wizard out of the box, Pascal `[Code]` for custom
pages, per-user installs (`PrivilegesRequired=lowest`), a clean uninstaller,
`/SILENT` for updates, and it is preinstalled/one `choco` away on GitHub's
Windows runners. NSIS would need more hand-written UI for the same result.

- Installs to `%LOCALAPPDATA%\Programs\IO` (no admin, no UAC).
- Pages: Welcome → licence/notice → **"What gets downloaded"** (each item, its
  source and size) → choices (tasks): install Ollama if missing, download the
  local model now, download voice + memory-search models now, desktop icon →
  install folder → Ready → install → the **setup console** → Finish (launch IO).
- The setup console is `setup-deps.ps1`, run visibly after the files are
  copied. It prints each step before doing it: `uv sync` (Python + packages,
  with uv's progress), Docker check (and, if missing, asks Y/N to run `winget
  install Docker.DockerDesktop`, else opens docker.com), Ollama (asks Y/N, then
  downloads `OllamaSetup.exe` from ollama.com and runs it), `ollama pull` (its
  own progress bar), optional `io doctor --fetch-embedder` and the Piper voice,
  `docker compose pull db`. Every third-party install is a Y/N prompt even when
  the task box was ticked, because the size and source are shown there.
- Shortcuts: Start menu + optional desktop → `.venv\Scripts\pythonw.exe -m
  io_assistant.app_entry`, working dir = install folder, icon `io.ico`.
- Uninstaller: Inno's, plus `.venv`/`python`/caches; asks whether to also delete
  IO's data (`~\.local\share\io` and the `io_pgdata` Docker volume). Never
  uninstalls Docker or Ollama (says so).
- Not code-signed yet → SmartScreen "unknown publisher" warning (documented in
  the README; signing is backlog).

## Decision 4 — Linux: self-extracting `.run` + `tar.gz`, TUI wizard

- **AppImage** — rejected: IO needs a writable venv, an external Ollama and
  Docker it can't contain; a Qt WebEngine AppImage is ~700 MB, needs FUSE (not
  default everywhere), and its read-only mount fights the self-update.
- **.deb / .rpm** — rejected for v0.1: per-distro packaging, root installs, and
  the dev machine (Arch) is neither. An AUR `PKGBUILD` is a cheap follow-up.
- **Chosen: `IO-<ver>-linux-x86_64.run`** (a POSIX shell header + the tarball;
  `sh IO-….run` or `chmod +x`) and the plain `.tar.gz` with `install.sh` inside.
  Works on any glibc x86_64 distro. Per-user install to
  `~/.local/share/io-app`, launcher `~/.local/bin/io-desktop`, app-menu entry
  `~/.local/share/applications/io.desktop`. `sudo` is used only for Docker /
  Ollama, only after asking.
- The wizard uses `whiptail` when present (most distros, Arch's `libnewt`) and
  falls back to plain prompts; `--yes` for unattended, `--update` for the
  self-update. Each step is shown before it runs with what it downloads and its
  size. Docker: `pacman -S docker docker-compose` / `apt install docker.io
  docker-compose-v2` / `dnf install docker docker-compose` + `systemctl enable
  --now docker` + `docker` group (with a re-login note). Ollama: Arch `pacman -S
  ollama` (or `ollama-cuda` when an NVIDIA GPU is present), elsewhere the
  official `https://ollama.com/install.sh` (shown, then run, after asking).
- `uninstall.sh` (also installed as `io-uninstall`): removes the app, launcher
  and menu entry; asks before deleting data; leaves Docker/Ollama alone.

## Decision 5 — macOS: follow-up

Technically close (uv, pywebview's Cocoa WebKit, Ollama.app and pgserver all
support macOS), but there is no Mac to test on, Docker Desktop on macOS is the
same heavy ask, and a downloadable app needs Apple signing + notarization (a
paid developer account) or users hit Gatekeeper. Do it after the embedded
Postgres lands, as a `.dmg` with an `.app` wrapper around the same uv layout.

## Decision 6 — updates for installed builds

The git updater (`updates/check.py`) needs a checkout; installs have none. An
install carries `install.json` (`{"kind": "release", "version", "platform"}`)
in its folder; when present the service uses **release updates** instead:

- **Check**: `GET https://github.com/<owner>/<repo>/releases/latest/download/latest.json`
  (`[updates] manifest_url`). GitHub redirects to its asset host. A plain GET of
  a public file: no API, no token, no IO identifiers, no cookies. On startup +
  every `interval_h`, only when `[updates] enabled`. `releases/latest` skips
  pre-releases, so rc builds never reach normal users. This is a new outbound
  host for installs → added to `rules/local-first.md` (case 7 extended).
- **Manifest** (made by CI from the built files): `{"version", "tag",
  "notes_url", "assets": {"linux-x86_64": {"name", "url", "sha256", "size"},
  "windows-x64": {...}}}`. Version compare is deterministic (`updates/release.py`,
  semver with pre-release ordering).
- **Apply** (only on "Update & restart"): download the asset for this platform
  into `~/.local/share/io/updates/`, verify its SHA-256 against the manifest,
  then hand off and exit (a process can't replace its own venv): Linux runs the
  new `.run` with `--update --yes --prefix <install>` detached (it waits for IO
  to exit, snapshots the DB, replaces the app files, `uv sync`, relaunches);
  Windows runs `IO-<ver>-setup.exe /SILENT /SUPPRESSMSGBOXES /RELAUNCH` (Inno
  closes nothing — IO has already exited — copies files, re-syncs, relaunches).
  `config.local.toml` and all data live outside what the update replaces.
- Source checkouts keep the git updater unchanged.

## Decision 7 — CI release workflow

`.github/workflows/release.yml`:

- Trigger: tag push `v*` (release), plus `workflow_dispatch` / pull requests
  touching `packaging/**` (build only, no release — validates the Windows
  installer compiles before anyone tags).
- `linux` job (ubuntu-latest): `setup-uv`, `packaging/linux/build.sh
  <version>` → `.run` + `.tar.gz`, then a smoke test: run the installer with
  `--yes --skip-deps --prefix` into a temp HOME and import the app.
- `windows` job (windows-latest): `setup-uv`, generate `io.ico`, stage via
  `packaging/windows/stage.ps1`, `iscc` (Inno Setup via choco if not present)
  → `IO-<ver>-setup.exe`.
- `release` job (tags only): download both, write `SHA256SUMS` and
  `latest.json` (`packaging/make_manifest.py`), `gh release create` — marked
  `--prerelease` when the tag has a `-` (e.g. `v0.1.0-rc1`).

## Testing

- Unit (real, no mocks): manifest parsing + version ordering, install-kind
  detection, the release check against a local `http.server`, SHA-256 verify,
  manifest generation.
- Linux: build the `.run` here, install into a clean prefix + temp HOME, launch
  `io-desktop`, see the waiting screen and `/app/`.
- Windows: `iscc` compile in CI; the wizard and `setup-deps.ps1` need a Windows
  machine to run end-to-end (not possible here).

## Out of scope / backlog

Embedded Postgres (above), macOS, code signing (Authenticode; GPG-signed
`SHA256SUMS`), AUR package, delta updates, a GUI (non-terminal) progress window
for the Windows dependency step.
