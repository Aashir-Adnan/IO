# Skill: cut a release (GitHub Releases + installers)

Read `knowledge/packaging.md` first. Design: `docs/superpowers/specs/2026-12-13-release-installers-design.md`.

**Pushing, tagging and creating a Release are outward-facing: get the user's
explicit yes for each.** Cut a pre-release (`vX.Y.Z-rcN`) before a real one.

## 0. Before tagging

1. Suite green: `IO_TEST_DATABASE_URL=postgresql+psycopg://io:io@localhost:5432/io_test uv run pytest -q`
   (`test_standby_panel` is a known evening flake).
2. Bump `version` in `pyproject.toml` if it's a new X.Y.Z (the tag is what the
   installers stamp; keep them in step). `uv lock` if dependencies changed —
   installs run `uv sync --frozen`, so a stale lock breaks them.
3. Build + test the Linux installer locally (below). If `packaging/windows/**`
   changed, push the branch first: the workflow runs on PRs touching
   `packaging/**` and compiles the Windows installer (`workflow_dispatch` too).

## 1. Local Linux check (no publishing)

```bash
packaging/linux/build.sh 0.1.0-rc1 /tmp/io-dist
S=$(mktemp -d); HOME=$S UV_CACHE_DIR=$HOME/.cache/uv sh /tmp/io-dist/IO-0.1.0-rc1-linux-x86_64.run --yes --skip-deps
```

Then point `$S/.local/share/io-app/config.local.toml` at a throwaway DB +
port (`database_url = ".../io_install_test"`, `[service] port = 8775`) and run
`HOME=$S $S/.local/bin/io-desktop`. The real `io` DB and port 8765 stay untouched.
Update path: build a second version, `make_manifest.py` it, serve the folder on
127.0.0.1, set `[updates] manifest_url`, then `GET /update?refresh=1` and
`POST /update/apply`. Uninstall: `HOME=$S PATH=<docker shim>:$PATH io-uninstall --yes`.
The shim stops it from halting the shared `io-db-1` container.

## 2. Tag → CI → Release (needs the user's yes)

```bash
git tag -a v0.1.0-rc1 -m "IO 0.1.0-rc1"
git push origin v0.1.0-rc1
```

`.github/workflows/release.yml` builds `IO-<v>-linux-x86_64.run` + `.tar.gz`
(ubuntu-22.04; smoke-installs into a temp HOME) and `IO-<v>-windows-x64-setup.exe`
(windows-latest, Inno Setup; smoke `uv sync` + import), then `gh release create`
with `latest.json` + `SHA256SUMS`. A `-` in the tag ⇒ `--prerelease`
(`releases/latest` skips it, so installs never auto-offer an rc).

## 3. After

- Check the Release page: 4 assets + `latest.json` + `SHA256SUMS`.
- Windows can only be exercised on a Windows machine: run the setup, open IO,
  then Account → Updates against the next rc.
- Note the release in `.claude/state/completed.md`.
