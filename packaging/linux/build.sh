#!/usr/bin/env bash
# Build the Linux release artifacts from this checkout:
#
#   packaging/linux/build.sh <version> [out_dir]
#
#   -> <out_dir>/IO-<version>-linux-x86_64.tar.gz   (app + uv + install.sh)
#   -> <out_dir>/IO-<version>-linux-x86_64.run      (the same, self-extracting)
#
# The payload is IO's tracked source (as it is in the working tree), a pinned
# `uv` binary (the one on PATH, or $UV_BIN) and the installer scripts. Python
# and the packages are NOT bundled: the installer runs `uv sync --frozen`
# against uv.lock, so the install matches the tested lock exactly.
#
# Env: UV_BIN (uv to bundle), IO_MANIFEST_URL (written into the release so
# installs know where to check for updates; CI sets it from the repo name).
set -euo pipefail

VERSION=${1:?usage: build.sh <version> [out_dir]}
VERSION=${VERSION#v}
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT=${2:-$ROOT/dist}
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"
NAME="IO-$VERSION-linux-x86_64"
UV_BIN=${UV_BIN:-$(command -v uv)}
MANIFEST_URL=${IO_MANIFEST_URL:-https://github.com/Aashir-Adnan/IO/releases/latest/download/latest.json}

STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
APP="$STAGE/io"
mkdir -p "$APP/bin"

cd "$ROOT"
# What an install needs at runtime: packaging/payload.txt (shared with Windows).
mapfile -t PATHS < <(grep -v '^\s*#' packaging/payload.txt | sed '/^\s*$/d')
git ls-files -z --cached --others --exclude-standard -- "${PATHS[@]}" | while IFS= read -r -d '' f; do
  [[ -e "$f" ]] || continue            # deleted in the working tree
  mkdir -p "$APP/$(dirname "$f")"
  cp -p "$f" "$APP/$f"
done
[[ -f LICENSE ]] && cp LICENSE "$APP/"

# The app icon (generated, git-ignored in the repo).
if [[ ! -f assets/io-512.png ]]; then
  uv run --quiet --no-project --with pillow python scripts/make_icon.py >/dev/null
fi
cp assets/io-512.png "$APP/assets/io-512.png"

# The signed phone APK + checksum record (IO serves it to the user's own phone
# behind the pairing code). No APK: warns and ships without; tag builds set
# IO_REQUIRE_PHONE_APK=1. See packaging/stage_phone_apk.py.
python3 packaging/stage_phone_apk.py "$APP/phone-app" --version "$VERSION"

cp "$UV_BIN" "$APP/bin/uv"
chmod 755 "$APP/bin/uv"
cp packaging/linux/install.sh packaging/linux/uninstall.sh "$APP/"
chmod 755 "$APP/install.sh" "$APP/uninstall.sh"

cat >"$APP/release.json" <<EOF
{"version": "$VERSION", "platform": "linux-x86_64", "manifest_url": "$MANIFEST_URL",
 "uv": "$("$UV_BIN" --version | awk '{print $2}')"}
EOF

# Reproducible-ish tarball: sorted, fixed owner, mtimes from the last commit.
MTIME=$(git log -1 --format=%ct 2>/dev/null || date +%s)
tar --sort=name --owner=0 --group=0 --numeric-owner --mtime="@$MTIME" \
    -C "$STAGE" -czf "$OUT/$NAME.tar.gz" io

# Self-extracting .run: the POSIX header, then the tarball.
cat packaging/linux/run-header.sh "$OUT/$NAME.tar.gz" >"$OUT/$NAME.run"
chmod 755 "$OUT/$NAME.run"

( cd "$OUT" && sha256sum "$NAME.tar.gz" "$NAME.run" >"$NAME.sha256" )
du -h "$OUT/$NAME.run" "$OUT/$NAME.tar.gz"
echo "built $OUT/$NAME.run"
