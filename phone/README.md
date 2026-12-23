# IO phone app

The Android companion to IO, the local-first assistant. Memory lives in
on-device SQLite. The phone has no model of its own and never calls a cloud AI:
it pairs with your own desktop IO (Settings → Pair phone, scan the QR) and talks
to it over your own private network (Tailscale or similar) with a bearer token.
The desktop's local model understands and phrases each chat turn
(`POST /phone/complete`); dates, retrieval and saving stay on the phone. Web
answers go through the desktop's self-hosted search, and memory can sync
through your own Google Drive app folder. Nothing is sent anywhere else.
Without a paired desktop, chat says to pair first; tasks and memory still open. The design is in
`docs/superpowers/specs/2026-09-23-phone-app-design.md`.

Android only; there is no iOS build.

## What you need

All free:

- **Flutter SDK** (stable; built with 3.50.3, which needs Gradle 9.5 / AGP 9.3 / Kotlin 2.4 and JDK 17, already set in `phone/android/`). Put `flutter` on `PATH`, or install it at
  `~/flutter`, or set `FLUTTER=/path/to/flutter/bin/flutter`.
- **Android SDK** with build-tools and a platform (Android Studio, or the
  command-line tools). The scripts default to `~/Android/Sdk`; set `ANDROID_HOME`
  to use another one.
- **JDK 17** (`JAVA_HOME`, or `java` on `PATH`).

## Test and debug build

```bash
cd phone
flutter pub get
flutter analyze
flutter test                 # no device needed: tests use sqflite_common_ffi
flutter build apk --debug    # build/app/outputs/flutter-apk/app-debug.apk
```

Install on a phone with USB debugging on: `flutter install` or
`adb install -r build/app/outputs/flutter-apk/app-debug.apk`.

## Signed release build

```bash
phone/tool/build_release.sh            # APK + AAB
phone/tool/build_release.sh --apk-only # just the APK
```

It builds `build/app/outputs/flutter-apk/app-release.apk` and
`build/app/outputs/bundle/release/app-release.aab`, checks the APK with
`apksigner verify`, refuses a debug-signed result, and prints the certificate's
SHA-256 and SHA-1 fingerprints.

Signing is free: it uses a keystore you make yourself. No Play Console account
is needed to sideload the APK. (Publishing on Google Play would need a $25
developer account; this project doesn't use one.)

### Release keystore

| File | Where | What |
|---|---|---|
| Keystore | `~/.config/io/android/io-release.jks` | the private signing key (alias `io-release`) |
| Password file | `~/.config/io/android/key.properties` (mode 600) | store/key password, alias, keystore path |

Neither is ever committed: `*.jks`, `*.keystore` and `key.properties` are
gitignored. Gradle looks for `key.properties` in this order:

1. `$IO_ANDROID_KEY_PROPERTIES`
2. `phone/android/key.properties`
3. `~/.config/io/android/key.properties`

If none exists, the release build falls back to the debug key (with a warning),
so other machines and CI can still build. `build_release.sh` won't accept that
result.

> **⚠️ Back up the keystore AND its password file. If you lose
> `io-release.jks` or its password, you can never ship an update that installs
> over the existing app. Android rejects an update signed with a different
> key, so every user would have to uninstall (losing the app's local data) and
> reinstall. Keep a copy of both files somewhere safe and offline, such as an
> encrypted USB stick or your password manager. Don't put them in this repo.**

To make a keystore on a new machine (only if you've never released before;
otherwise restore your backup):

```bash
mkdir -p ~/.config/io/android && chmod 700 ~/.config/io/android
keytool -genkeypair -keystore ~/.config/io/android/io-release.jks \
  -storetype PKCS12 -alias io-release -keyalg RSA -keysize 4096 -validity 10000 \
  -dname "CN=IO, OU=IO, O=IO"
```

Then write `~/.config/io/android/key.properties` (`chmod 600`):

```properties
storePassword=<the password>
keyPassword=<the same password; PKCS12 uses one>
keyAlias=io-release
storeFile=/home/<you>/.config/io/android/io-release.jks
```

### Google sign-in uses the signing fingerprint

The Android OAuth client for Drive sync is tied to the APK's signing
certificate SHA-1. A release build is signed with a different key than a debug
build, so add the release SHA-1 (printed by `build_release.sh`) to that OAuth
client in your Google Cloud project, or sign-in will fail on release builds.

## Versions

`pubspec.yaml` `version: X.Y.Z+N` becomes `versionName` X.Y.Z and `versionCode`
N. Android installs an update only if its `versionCode` is higher than the
installed one, so bump `+N` for every release you hand out, e.g.
`1.0.0+1` → `1.0.1+2`. You can also override it for a single build:
`flutter build apk --release --build-name 1.0.1 --build-number 2`.

`tool/build_release.sh` refuses to build unless `+N` is higher than the `versionCode` pinned in
`packaging/phone_apk.json`; the phone's in-app "Update available" (from the paired desktop) relies on it.

## Layout

- `lib/core/`: Dart ports of the desktop modules (dates, resolver, extraction,
  persist, query, plan, LLM calls, orchestrator, home server).
- `lib/sync/`: memory sync, same wire protocol as `io_assistant/sync/`.
- `lib/features/`: screens (onboarding, chat, tasks, settings).
- `assets/prompts/`: copies of the desktop prompts; `tool/sync_prompts.py`
  regenerates them.
- `tool/build_release.sh`: the signed release build.
