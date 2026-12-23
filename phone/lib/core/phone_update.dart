/// The phone's own updater. The source of truth is the paired desktop (local
/// first): `GET /phone/version` says which phone build its installer carries,
/// `GET /phone/app.apk` is that exact file, both over the bearer-token link.
/// No store, no GitHub, no third host. Android never allows a silent update:
/// we download, check the SHA-256, and hand the file to the system installer,
/// where the user taps Install. Everything here is deterministic; no model.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;

import 'home_server.dart';

/// What this desktop offers.
class PhoneVersion {
  final String name;
  final int code;
  final int size;
  final String sha256;
  final String path;
  const PhoneVersion(this.name, this.code, this.size, this.sha256, this.path);

  /// Strict: anything off is null, never a half-trusted offer.
  static PhoneVersion? tryParse(Object? j) {
    if (j is! Map) return null;
    final name = j['versionName'], code = j['versionCode'], size = j['size'];
    final sha = j['sha256'], path = j['path'];
    if (name is! String || name.isEmpty || name.length > 64) return null;
    if (code is! int || code <= 0 || size is! int || size <= 0) return null;
    if (sha is! String || !RegExp(r'^[0-9a-fA-F]{64}$').hasMatch(sha)) return null;
    if (path is! String || !path.startsWith('/phone/') || path.contains('..')) return null;
    return PhoneVersion(name, code, size, sha.toLowerCase(), path);
  }
}

/// This app's own build (from Android's PackageInfo).
class InstalledVersion {
  final String name;
  final int code;
  const InstalledVersion(this.name, this.code);
}

/// The desktop side. [fetchOffer] never throws: not paired, unreachable, 404,
/// odd JSON, all come back as null (the phone then says nothing).
abstract class UpdateSource {
  Future<PhoneVersion?> fetchOffer();

  /// Download the offered APK to [dest], reporting 0..1. Verifies size and
  /// SHA-256; on any mismatch deletes the file and throws [UpdateFailure].
  Future<void> download(PhoneVersion v, File dest, void Function(double) onProgress,
      {bool Function()? cancelled});
}

class UpdateFailure implements Exception {
  final String message;
  const UpdateFailure(this.message);
  @override
  String toString() => message;
}

class _DigestSink implements Sink<Digest> {
  Digest? value;
  @override
  void add(Digest d) => value = d;
  @override
  void close() {}
}

class DesktopUpdateSource implements UpdateSource {
  final http.Client _http;
  final Future<HomeServer?> Function() _home;
  final Duration timeout;
  DesktopUpdateSource(this._http, this._home, {this.timeout = const Duration(seconds: 8)});

  @override
  Future<PhoneVersion?> fetchOffer() async {
    try {
      final h = await _home();
      if (h == null || h.baseUrl.isEmpty || h.token.isEmpty) return null;
      final r = await _http
          .get(Uri.parse('${h.baseUrl}/phone/version'), headers: _auth(h))
          .timeout(timeout);
      if (r.statusCode != 200) return null;
      return PhoneVersion.tryParse(jsonDecode(utf8.decode(r.bodyBytes)));
    } catch (_) {
      return null;
    }
  }

  Map<String, String> _auth(HomeServer h) => {'Authorization': 'Bearer ${h.token}'};

  @override
  Future<void> download(PhoneVersion v, File dest, void Function(double) onProgress,
      {bool Function()? cancelled}) async {
    final part = File('${dest.path}.part');
    try {
      final h = await _home();
      if (h == null || h.token.isEmpty) throw const UpdateFailure("This phone isn't paired with your computer.");
      await part.parent.create(recursive: true);
      final req = http.Request('GET', Uri.parse('${h.baseUrl}${v.path}'))..headers.addAll(_auth(h));
      final resp = await _http.send(req).timeout(timeout);
      if (resp.statusCode != 200) {
        throw const UpdateFailure("Your computer didn't hand over the update. Try again in a moment.");
      }
      final sink = part.openWrite();
      final digest = _DigestSink();
      final hasher = sha256.startChunkedConversion(digest);
      var got = 0;
      try {
        await for (final chunk in resp.stream.timeout(timeout)) {
          if (cancelled?.call() ?? false) throw const UpdateFailure('Cancelled.');
          sink.add(chunk);
          hasher.add(chunk);
          got += chunk.length;
          if (got > v.size) break;              // longer than promised: stop reading
          onProgress(got / v.size);
        }
      } finally {
        await sink.close();
      }
      hasher.close();
      if (got != v.size || digest.value.toString() != v.sha256) {
        throw const UpdateFailure("The download didn't match what your computer announced, so it "
            'was thrown away. Try again.');
      }
      if (await dest.exists()) await dest.delete();
      await part.rename(dest.path);
    } on UpdateFailure {
      await _tryDelete(part);
      rethrow;
    } catch (_) {
      await _tryDelete(part);
      throw const UpdateFailure("The download was interrupted. Check that your computer is "
          'reachable and try again.');
    }
  }

  static Future<void> _tryDelete(File f) async {
    try {
      if (await f.exists()) await f.delete();
    } catch (_) {}
  }
}

/// Android's side: own version, cache folder, the "install unknown apps"
/// permission, and the hand-off to the package installer.
abstract class PhoneInstaller {
  Future<InstalledVersion?> installed();
  Future<Directory?> updateDir();
  Future<bool> canInstall();
  Future<void> openInstallSettings();
  Future<void> install(File apk);
}

/// Our own MethodChannel (MainActivity.kt), instead of a plugin: the whole
/// native surface is ~60 lines we can read, with no extra network code, no
/// analytics and no dependency to keep patched for what is a security-
/// sensitive step. See .claude/knowledge/phone-app.md.
class ChannelInstaller implements PhoneInstaller {
  static const _c = MethodChannel('io/updater');

  @override
  Future<InstalledVersion?> installed() async {
    try {
      final m = await _c.invokeMapMethod<String, Object?>('version');
      final code = m?['code'], name = m?['name'];
      return code is int && name is String ? InstalledVersion(name, code) : null;
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }

  @override
  Future<Directory?> updateDir() async {
    try {
      final p = await _c.invokeMethod<String>('updateDir');
      return p == null ? null : Directory(p);
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }

  @override
  Future<bool> canInstall() async {
    try {
      return await _c.invokeMethod<bool>('canInstall') ?? false;
    } on MissingPluginException {
      return false;
    } on PlatformException {
      return false;
    }
  }

  @override
  Future<void> openInstallSettings() async {
    try {
      await _c.invokeMethod<void>('openInstallSettings');
    } on MissingPluginException {
      // not Android
    } on PlatformException {
      // nothing to open
    }
  }

  @override
  Future<void> install(File apk) async {
    try {
      await _c.invokeMethod<void>('install', {'path': apk.path});
    } on MissingPluginException {
      throw const UpdateFailure("This device can't install updates from IO.");
    } on PlatformException catch (e) {
      throw UpdateFailure(e.message ?? "Android didn't open the installer.");
    }
  }
}
