#!/usr/bin/env bash
# Build a signed release APK + AAB of the IO phone app and verify the signature.
#
#   phone/tool/build_release.sh            # APK + AAB
#   phone/tool/build_release.sh --apk-only # just the APK
#
# Signing is free: a self-made keystore (see phone/README.md). The keystore and
# its password file stay outside git; Gradle finds key.properties via
# $IO_ANDROID_KEY_PROPERTIES, phone/android/key.properties, or
# ~/.config/io/android/key.properties. This script refuses to finish if the
# result is signed with the debug key. Nothing is uploaded anywhere.
set -euo pipefail

PHONE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APK_ONLY=0
[[ "${1:-}" == "--apk-only" ]] && APK_ONLY=1

die() { echo "build_release: $*" >&2; exit 1; }

# --- Flutter SDK -------------------------------------------------------------
FLUTTER_BIN="${FLUTTER:-}"
if [[ -z "$FLUTTER_BIN" ]]; then
  for c in "$(command -v flutter || true)" \
           "$HOME/flutter/bin/flutter" \
           "$HOME/development/flutter/bin/flutter" \
           "$HOME/.local/share/flutter/bin/flutter" \
           "$HOME/sdk/flutter/bin/flutter" \
           /opt/flutter/bin/flutter; do
    [[ -n "$c" && -x "$c" ]] && { FLUTTER_BIN="$c"; break; }
  done
fi
[[ -x "$FLUTTER_BIN" ]] || die "Flutter SDK not found. Install it (free, see phone/README.md) or set FLUTTER=/path/to/flutter/bin/flutter"

# --- Android SDK + JDK -------------------------------------------------------
export ANDROID_HOME="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Android/Sdk}}"
[[ -d "$ANDROID_HOME" ]] || die "Android SDK not found at $ANDROID_HOME (set ANDROID_HOME)"
if [[ -z "${JAVA_HOME:-}" ]]; then
  JAVA_HOME="$(dirname "$(dirname "$(readlink -f "$(command -v java)")")")" \
    || die "no java on PATH; set JAVA_HOME to a JDK 17"
  export JAVA_HOME
fi
APKSIGNER="$(ls -d "$ANDROID_HOME"/build-tools/*/apksigner 2>/dev/null | sort -V | tail -1)"
[[ -x "$APKSIGNER" ]] || die "apksigner not found under $ANDROID_HOME/build-tools"

# --- Signing config present? ---------------------------------------------------
KEYPROPS=""
for c in "${IO_ANDROID_KEY_PROPERTIES:-}" "$PHONE_DIR/android/key.properties" "$HOME/.config/io/android/key.properties"; do
  [[ -n "$c" && -f "$c" ]] && { KEYPROPS="$c"; break; }
done
[[ -n "$KEYPROPS" ]] || die "no key.properties found; create the release keystore first (phone/README.md, 'Release keystore')"
echo "build_release: signing with $KEYPROPS"

# --- versionCode must go up with every APK you hand out --------------------------
python3 "$PHONE_DIR/tool/version_check.py" pubspec || die "bump the version in phone/pubspec.yaml"

# --- Build ------------------------------------------------------------------
cd "$PHONE_DIR"
"$FLUTTER_BIN" config --android-sdk "$ANDROID_HOME" >/dev/null
"$FLUTTER_BIN" pub get
"$FLUTTER_BIN" build apk --release
[[ $APK_ONLY -eq 1 ]] || "$FLUTTER_BIN" build appbundle --release

APK="$PHONE_DIR/build/app/outputs/flutter-apk/app-release.apk"
AAB="$PHONE_DIR/build/app/outputs/bundle/release/app-release.aab"
[[ -f "$APK" ]] || die "expected $APK"
python3 "$PHONE_DIR/tool/version_check.py" apk "$APK" || die "version check failed"

# --- Verify --------------------------------------------------------------------
CERTS="$("$APKSIGNER" verify --verbose --print-certs "$APK")" || die "apksigner verify FAILED for $APK"
if grep -q "CN=Android Debug" <<<"$CERTS"; then
  die "APK is signed with the DEBUG key, not the release keystore"
fi
SHA256="$(grep -m1 'certificate SHA-256 digest' <<<"$CERTS" | awk '{print $NF}')"
SHA1="$(grep -m1 'certificate SHA-1 digest' <<<"$CERTS" | awk '{print $NF}')"

echo
echo "Verified: $APK"
grep -E '^Verified using v[0-9]' <<<"$CERTS" | sed 's/^/  /'
echo "  signer: $(grep -m1 'certificate DN' <<<"$CERTS" | sed 's/.*certificate DN: //')"
echo "  cert SHA-256: $SHA256"
echo "  cert SHA-1:   $SHA1"
[[ $APK_ONLY -eq 1 ]] || { [[ -f "$AAB" ]] && echo "AAB: $AAB"; }
