/// The phone-update state machine (pure: the desktop, Android and the clock are
/// injected, so it is tested without a phone). Never auto-installs: every step
/// past "available" starts from a tap, and Android's own Install dialog is the
/// last word. Nothing is shown unless the paired desktop offers a higher
/// versionCode, and no failure to *check* is ever surfaced.
library;

import 'dart:io';

import 'package:flutter/foundation.dart';

import '../../core/phone_update.dart';
import '../../core/secure_store.dart';

enum UpdatePhase {
  none,            // nothing to offer (or can't tell): the UI shows nothing
  available,       // the desktop carries a newer build
  downloading,
  needsPermission, // downloaded; Android must first allow IO to install
  installing,      // handed to the system installer
  failed,          // download or hand-off failed; [error] says how
}

class UpdateState extends ChangeNotifier {
  static const dismissedKey = 'update_dismissed_code';

  final UpdateSource source;
  final PhoneInstaller installer;
  final KeyValueStore kv;
  final DateTime Function() now;
  final Duration throttle;

  UpdatePhase phase = UpdatePhase.none;
  PhoneVersion? offer;
  InstalledVersion? current;
  double progress = 0;
  String? error;
  int? _dismissed;
  DateTime? _lastCheck;
  File? _apk;
  bool _checking = false;
  bool _disposed = false;
  bool _cancel = false;

  UpdateState({
    required this.source, required this.installer, required this.kv,
    DateTime Function()? now, this.throttle = const Duration(hours: 1),
  }) : now = now ?? DateTime.now;

  /// The small notice at the top of the app.
  bool get noticeVisible =>
      offer != null && phase != UpdatePhase.none &&
      (phase != UpdatePhase.available || _dismissed != offer!.code);

  bool get busy => phase == UpdatePhase.downloading;

  void _set(UpdatePhase p, {String? err}) {
    phase = p;
    error = err;
    if (!_disposed) notifyListeners();
  }

  /// App start and each return to the foreground. Throttled (it is a network
  /// call to the desktop); [force] skips that. Never throws, never reports a
  /// failure: unpaired or unreachable simply leaves the state as it was.
  Future<void> check({bool force = false}) async {
    if (_checking || busy) return;
    final t = now();
    if (phase == UpdatePhase.needsPermission) {
      // Back from Android's permission screen? Carry on; otherwise wait for it.
      if (_apk != null && await installer.canInstall()) await _handOff();
      return;
    }
    final handedOff = phase == UpdatePhase.installing;   // a cancelled installer: re-evaluate now
    if (!force && !handedOff && _lastCheck != null && t.difference(_lastCheck!) < throttle) return;
    _checking = true;
    try {
      _lastCheck = t;
      final cur = await installer.installed();
      if (cur == null) return;                       // not Android / unknown: say nothing
      current = cur;
      final o = await source.fetchOffer();
      if (o == null) {
        // Unreachable or not paired: keep what we knew, but a stale "installing"
        // after a cancelled installer goes back to the offer.
        if (phase == UpdatePhase.installing) _set(UpdatePhase.available);
        return;
      }
      if (o.code <= cur.code) {
        offer = null;
        _apk = null;
        if (phase != UpdatePhase.none) _set(UpdatePhase.none);
        await _cleanup();
        return;
      }
      _dismissed ??= int.tryParse(await kv.read(key: dismissedKey) ?? '');
      offer = o;
      _set(UpdatePhase.available);
    } catch (_) {
      // a check never errors
    } finally {
      _checking = false;
    }
  }

  /// "Later": hide this version's notice for good. A higher build shows again.
  Future<void> dismiss() async {
    final o = offer;
    if (o == null || phase != UpdatePhase.available) return;
    _dismissed = o.code;
    await kv.write(key: dismissedKey, value: '${o.code}');
    if (!_disposed) notifyListeners();
  }

  /// The user's tap on "Download & install".
  Future<void> start() async {
    final o = offer;
    if (o == null || busy || phase == UpdatePhase.installing) return;
    _cancel = false;
    progress = 0;
    _set(UpdatePhase.downloading);
    try {
      final dir = await installer.updateDir();
      if (dir == null) throw const UpdateFailure("This device can't install updates from IO.");
      final dest = File('${dir.path}/io-${o.code}.apk');
      await source.download(o, dest, (p) {
        progress = p.clamp(0.0, 1.0);
        if (!_disposed) notifyListeners();
      }, cancelled: () => _cancel);
      _apk = dest;
    } on UpdateFailure catch (e) {
      return _set(UpdatePhase.failed, err: e.message);
    } catch (_) {
      return _set(UpdatePhase.failed, err: "The download didn't finish. Try again.");
    }
    await _handOff();
  }

  void cancel() => _cancel = true;

  Future<void> _handOff() async {
    final apk = _apk;
    if (apk == null) return _set(UpdatePhase.available);
    if (!await installer.canInstall()) return _set(UpdatePhase.needsPermission);
    try {
      _set(UpdatePhase.installing);
      await installer.install(apk);
    } on UpdateFailure catch (e) {
      _set(UpdatePhase.failed, err: e.message);
    } catch (_) {
      _set(UpdatePhase.failed, err: "Android didn't open the installer.");
    }
  }

  /// "Allow" on the rationale: open Android's per-app "install unknown apps".
  Future<void> openPermissionSettings() => installer.openInstallSettings();

  /// Back to the offer after a failure.
  void retry() {
    if (phase == UpdatePhase.failed) _set(offer == null ? UpdatePhase.none : UpdatePhase.available);
  }

  Future<void> _cleanup() async {
    try {
      final d = await installer.updateDir();
      if (d == null || !await d.exists()) return;
      await for (final f in d.list()) {
        if (f is File) await f.delete();
      }
    } catch (_) {}
  }

  @override
  void dispose() {
    _disposed = true;
    super.dispose();
  }
}
