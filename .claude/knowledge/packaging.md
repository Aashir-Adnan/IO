# Packaging + release installers (2026-12-13)

Design: `docs/superpowers/specs/2026-12-13-release-installers-design.md`.
Recipe: `skills/cut-release.md`. The older PyInstaller exe (`packaging/io.spec`,
`dev.ps1 build`) is in `desktop-app.md` → "Packaging (Phase 2B)". It still works
but is not the release path.

## Shape: bundled uv + source + uv.lock (no frozen build)

An installer ships IO's source (`packaging/payload.txt`, shared by both
platforms), a pinned `uv` binary, its own scripts, `release.json` and the icon.
At install time `uv sync --frozen --no-dev --python 3.12` downloads CPython into
`<install>/python` (`UV_PYTHON_PREFERENCE=only-managed`, so OS Python upgrades
can't break it) and the locked wheels into `<install>/.venv`. Artifacts are
~18 MB. The launcher is `.venv/{bin/python,Scripts/pythonw.exe} -m
io_assistant.app_entry`, with CWD = the install folder, so `load_config` reads
`config.toml` + `config.local.toml` there. Postgres is still the Docker
container (`docker compose -p io -f <install>/docker-compose.yml`, the same
project and volume `io_io_pgdata` as a source checkout, so the two share data
on one machine). **Embedded Postgres (`pixeltable-pgserver`) is the next step**
(backlog); evaluating it was blocked by the session's permission policy.

## Files

- `packaging/linux/build.sh <ver> [out]` → `IO-<ver>-linux-x86_64.tar.gz` +
  `.run` (`run-header.sh` + the tarball). It copies the working tree's tracked
  and untracked-but-not-ignored files, so a local build includes uncommitted work.
- `packaging/linux/install.sh` — the wizard (whiptail, else plain prompts).
  Per-user install to `~/.local/share/io-app`, plus `~/.local/bin/io-desktop`,
  `io-uninstall` and `applications/io.desktop`. Third-party installs (Docker,
  Ollama) need an explicit yes. `--yes` alone never installs them;
  `--install-deps` allows it. `--skip-deps` covers only the app and Python
  (used by CI). `--update --yes --prefix P --wait-pid N` is the self-update: it
  waits for IO to exit, `pg_dump`s the configured DB to
  `~/.local/share/io/backups/pre-update-<old>.sql` (keeps 3), swaps files
  (old ones in `.rollback/`), runs `uv sync` (rolling back on failure), writes
  `install.json` and relaunches (unless `--no-launch`). It logs to
  `~/.local/share/io/update.log`. A machine without an NVIDIA GPU gets
  `[voice] stt_provider = "whisper"` in a fresh `config.local.toml`.
- `packaging/linux/uninstall.sh` — keeps data unless asked (or `--purge`).
- `packaging/windows/stage.ps1 -Version v [-Compile]` → `build/windows/stage`
  then ISCC → `dist/IO-<ver>-windows-x64-setup.exe`.
- `packaging/windows/io.iss` — Inno Setup 6, `PrivilegesRequired=lowest`,
  `{localappdata}\Programs\IO`. The downloads page is `downloads.txt`
  (InfoBefore). Tasks: docker / ollama / model / extras / desktop icon.
  `CurStepChanged(ssPostInstall)` runs `setup-deps.ps1` in a visible console
  and checks its exit code. `/SILENT` ⇒ `-Update`. `/RELAUNCH` opens IO at the
  end. Uninstall asks whether to delete data (`docker rm -f io-db-1`, `volume
  rm io_io_pgdata`, `~\.local\share\io`).
- `packaging/windows/setup-deps.ps1` — the console step: uv sync, Docker
  (winget after a yes), the db image, Ollama (`OllamaSetup.exe` after a yes),
  `ollama pull`, then embedder + Piper. `-Update` does only the snapshot, uv
  sync and `install.json`.
- `packaging/make_manifest.py <dir> <tag> <owner/repo>` → `latest.json` (per
  platform: the `.run` / `-setup.exe`, sha256, size) + `SHA256SUMS`.
- `.github/workflows/release.yml` — runs on `v*` tags, PRs touching `packaging/**`
  and `workflow_dispatch`. It contains the only Windows verification there is.

## Updates for installs — `io_assistant/updates/release.py`

`install.json` in the install folder (`{"kind": "release", "version",
"platform", "manifest_url"}`) switches the service from the git
`UpdateChecker` to `ReleaseUpdater` (`make_updater`). The check is one GET of
`manifest_url` (`[updates] manifest_url` overrides it) with semver ordering
(`parse_version`: a release sorts after its rcs, and rc10 sorts after rc9).
`UpdateStatus` gained `kind`/`version`/`latest`/`notes_url`/`asset`.
`POST /update/apply` with `kind == "release"` calls `apply_release` (download →
SHA-256 verify → detached `update_command`) and then exits. A failure returns
502 and IO keeps running. The frontend message reads "IO X is available (you
have Y)". `io update --check` works for installs too. Local-first rule case 7
covers the GET.

## Verified 2026-12-13 (Arch, this machine)

The build is 18 MB. A clean-HOME install took 8 s with a warm uv cache. The
full wizard pass found Docker, Ollama and the model, and the db image pull,
embedder and voice steps all ran. `io-desktop` showed the waiting screen, then
the `/app/` home screen, and the local model answered. The rc1 → rc2 update ran
through the UI endpoints against a 127.0.0.1 manifest: the snapshot, swap,
`uv sync` and relaunch worked and `config.local.toml` was kept. Uninstall
worked. None of the Windows files have been run: no Windows machine, no
`pwsh`, no ISCC here.
