import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:io_phone/core/home_server.dart';
import 'package:io_phone/core/phone_update.dart';
import 'package:io_phone/core/secure_store.dart';
import 'package:io_phone/features/update/update_state.dart';

class MemKv implements KeyValueStore {
  final data = <String, String>{};
  @override
  Future<void> write({required String key, required String? value}) async {
    if (value == null) { data.remove(key); } else { data[key] = value; }
  }
  @override
  Future<String?> read({required String key}) async => data[key];
}

PhoneVersion offer(int code, {String name = '0.2.0'}) =>
    PhoneVersion(name, code, 100, 'a' * 64, '/phone/app.apk');

class FakeSource implements UpdateSource {
  PhoneVersion? next;
  int fetches = 0;
  Object? failWith;
  final progressSteps = [0.25, 1.0];
  @override
  Future<PhoneVersion?> fetchOffer() async { fetches++; return next; }
  @override
  Future<void> download(PhoneVersion v, File dest, void Function(double) onProgress,
      {bool Function()? cancelled}) async {
    for (final p in progressSteps) { onProgress(p); }
    if (failWith != null) throw failWith!;
    await dest.writeAsBytes([1, 2, 3]);
  }
}

class FakeInstaller implements PhoneInstaller {
  InstalledVersion? me = const InstalledVersion('0.1.0', 5);
  bool allowed = true;
  final Directory dir;
  final installs = <String>[];
  int settingsOpened = 0;
  FakeInstaller(this.dir);
  @override Future<InstalledVersion?> installed() async => me;
  @override Future<Directory?> updateDir() async => dir;
  @override Future<bool> canInstall() async => allowed;
  @override Future<void> openInstallSettings() async => settingsOpened++;
  @override Future<void> install(File apk) async => installs.add(apk.path);
}

void main() {
  late Directory tmp;
  late FakeSource src;
  late FakeInstaller inst;
  late MemKv kv;
  late DateTime clock;
  late UpdateState st;

  setUp(() {
    tmp = Directory.systemTemp.createTempSync('upd');
    src = FakeSource();
    inst = FakeInstaller(tmp);
    kv = MemKv();
    clock = DateTime(2026, 12, 23, 9);
    st = UpdateState(source: src, installer: inst, kv: kv, now: () => clock);
  });
  tearDown(() => tmp.deleteSync(recursive: true));

  test('nothing offered: stays silent', () async {
    await st.check();
    expect(st.phase, UpdatePhase.none);
    expect(st.noticeVisible, isFalse);
  });

  test('same or older build on the desktop: silent', () async {
    src.next = offer(5);
    await st.check();
    expect(st.noticeVisible, isFalse);
    src.next = offer(4);
    await st.check(force: true);
    expect(st.noticeVisible, isFalse);
  });

  test('a higher versionCode shows the notice with the target version', () async {
    src.next = offer(6, name: '0.2.0');
    await st.check();
    expect(st.phase, UpdatePhase.available);
    expect(st.noticeVisible, isTrue);
    expect(st.offer!.name, '0.2.0');
    expect(st.current!.name, '0.1.0');
  });

  test('unpaired or unreachable (null offer) never errors or shows anything', () async {
    src.next = null;
    await st.check();
    expect(st.phase, UpdatePhase.none);
    expect(st.error, isNull);
  });

  test('an unreachable desktop later keeps an already-known offer', () async {
    src.next = offer(6);
    await st.check();
    src.next = null;
    await st.check(force: true);
    expect(st.noticeVisible, isTrue);
  });

  test('not Android (no own version): silent', () async {
    inst.me = null;
    src.next = offer(9);
    await st.check();
    expect(st.noticeVisible, isFalse);
  });

  test('checks are throttled; force and a later hour are not', () async {
    src.next = offer(6);
    await st.check();
    await st.check();
    expect(src.fetches, 1);
    clock = clock.add(const Duration(minutes: 59));
    await st.check();
    expect(src.fetches, 1);
    clock = clock.add(const Duration(minutes: 2));
    await st.check();
    expect(src.fetches, 2);
    await st.check(force: true);
    expect(src.fetches, 3);
  });

  test('Later hides that version, persists, and a newer build shows again', () async {
    src.next = offer(6);
    await st.check();
    await st.dismiss();
    expect(st.noticeVisible, isFalse);
    expect(kv.data[UpdateState.dismissedKey], '6');

    // a fresh app start remembers it
    final st2 = UpdateState(source: src, installer: inst, kv: kv, now: () => clock);
    await st2.check();
    expect(st2.noticeVisible, isFalse);

    src.next = offer(7, name: '0.3.0');
    await st2.check(force: true);
    expect(st2.noticeVisible, isTrue);
    expect(st2.offer!.name, '0.3.0');
  });

  test('tap: downloads with progress then hands the file to the installer', () async {
    src.next = offer(6);
    await st.check();
    final seen = <double>[];
    st.addListener(() => seen.add(st.progress));
    await st.start();
    expect(seen, containsAllInOrder([0.25, 1.0]));
    expect(st.phase, UpdatePhase.installing);
    expect(inst.installs, ['${tmp.path}/io-6.apk']);
    expect(File(inst.installs.single).existsSync(), isTrue);
  });

  test('never installs by itself: a check alone does not touch the installer', () async {
    src.next = offer(6);
    await st.check();
    expect(inst.installs, isEmpty);
    expect(st.phase, UpdatePhase.available);
  });

  test('without the unknown-apps permission it waits, then continues once allowed', () async {
    inst.allowed = false;
    src.next = offer(6);
    await st.check();
    await st.start();
    expect(st.phase, UpdatePhase.needsPermission);
    expect(inst.installs, isEmpty);
    await st.openPermissionSettings();
    expect(inst.settingsOpened, 1);

    await st.check();                       // back from settings, still not allowed
    expect(st.phase, UpdatePhase.needsPermission);
    inst.allowed = true;
    await st.check();                       // back from settings, allowed
    expect(st.phase, UpdatePhase.installing);
    expect(inst.installs, hasLength(1));
  });

  test('checksum failure surfaces a calm message and installs nothing', () async {
    src.next = offer(6);
    await st.check();
    src.failWith = const UpdateFailure("The download didn't match what your computer announced.");
    await st.start();
    expect(st.phase, UpdatePhase.failed);
    expect(st.error, contains("didn't match"));
    expect(inst.installs, isEmpty);
    st.retry();
    expect(st.phase, UpdatePhase.available);
  });

  test('a cancelled installer returns to the offer on the next foreground', () async {
    src.next = offer(6);
    await st.check();
    await st.start();
    expect(st.phase, UpdatePhase.installing);
    await st.check();                       // user backed out: still build 5
    expect(st.phase, UpdatePhase.available);
  });

  test('after a successful update the leftover download is removed', () async {
    src.next = offer(6);
    await st.check();
    await st.start();
    inst.me = const InstalledVersion('0.2.0', 6);
    await st.check();
    expect(st.phase, UpdatePhase.none);
    expect(tmp.listSync(), isEmpty);
  });

  group('DesktopUpdateSource', () {
    final apk = List<int>.generate(2000, (i) => i % 251);
    final sum = sha256.convert(apk).toString();
    final home = HomeServer('http://100.64.0.2:8765', 'tok');

    PhoneVersion ver({String? sha, int? size}) =>
        PhoneVersion('0.2.0', 6, size ?? apk.length, sha ?? sum, '/phone/app.apk');

    DesktopUpdateSource make(MockClient c, {HomeServer? h}) =>
        DesktopUpdateSource(c, () async => h ?? home);

    test('fetchOffer sends the bearer token and parses the offer', () async {
      late http.Request seen;
      final s = make(MockClient((r) async {
        seen = r;
        return http.Response(
            '{"versionName":"0.2.0","versionCode":6,"size":2000,"sha256":"$sum","path":"/phone/app.apk"}',
            200);
      }));
      final o = await s.fetchOffer();
      expect(o!.code, 6);
      expect(seen.url.toString(), 'http://100.64.0.2:8765/phone/version');
      expect(seen.headers['Authorization'], 'Bearer tok');
    });

    test('fetchOffer: 404, odd JSON, offline, unpaired are all just null', () async {
      expect(await make(MockClient((_) async => http.Response('', 404))).fetchOffer(), isNull);
      expect(await make(MockClient((_) async => http.Response('{"versionCode":"x"}', 200))).fetchOffer(), isNull);
      expect(await make(MockClient((_) async => throw const SocketException('down'))).fetchOffer(), isNull);
      expect(await DesktopUpdateSource(MockClient((_) async => http.Response('{}', 200)), () async => null).fetchOffer(), isNull);
    });

    test('a path that leaves /phone/ is refused', () {
      expect(PhoneVersion.tryParse({'versionName': 'x', 'versionCode': 1, 'size': 1, 'sha256': sum, 'path': '/health'}), isNull);
      expect(PhoneVersion.tryParse({'versionName': 'x', 'versionCode': 1, 'size': 1, 'sha256': sum, 'path': '/phone/../x'}), isNull);
    });

    test('download verifies size + SHA-256 and reports progress', () async {
      final tmp = Directory.systemTemp.createTempSync('dl');
      addTearDown(() => tmp.deleteSync(recursive: true));
      final dest = File('${tmp.path}/u/io-6.apk');
      final progress = <double>[];
      await make(MockClient.streaming((r, _) async => http.StreamedResponse(
              Stream.fromIterable([apk.sublist(0, 500), apk.sublist(500)]), 200)))
          .download(ver(), dest, progress.add);
      expect(dest.readAsBytesSync(), apk);
      expect(progress.last, 1.0);
      expect(File('${dest.path}.part').existsSync(), isFalse);
    });

    test('download with the wrong checksum is deleted and fails', () async {
      final tmp = Directory.systemTemp.createTempSync('dl');
      addTearDown(() => tmp.deleteSync(recursive: true));
      final dest = File('${tmp.path}/io-6.apk');
      final bad = List<int>.of(apk)..[10] ^= 1;
      await expectLater(
          make(MockClient.streaming((r, _) async => http.StreamedResponse(Stream.value(bad), 200)))
              .download(ver(), dest, (_) {}),
          throwsA(isA<UpdateFailure>()));
      expect(dest.existsSync(), isFalse);
      expect(File('${dest.path}.part').existsSync(), isFalse);
    });

    test('download shorter, longer or non-200 is rejected, nothing left behind', () async {
      final tmp = Directory.systemTemp.createTempSync('dl');
      addTearDown(() => tmp.deleteSync(recursive: true));
      final dest = File('${tmp.path}/io-6.apk');
      for (final r in [
        http.StreamedResponse(Stream.value(apk.sublist(0, 1000)), 200),
        http.StreamedResponse(Stream.value([...apk, 9, 9, 9]), 200),
        http.StreamedResponse(Stream.value(const <int>[]), 401),
      ]) {
        await expectLater(
            make(MockClient.streaming((_, __) async => r)).download(ver(), dest, (_) {}),
            throwsA(isA<UpdateFailure>()));
        expect(dest.existsSync(), isFalse);
        expect(File('${dest.path}.part').existsSync(), isFalse);
      }
    });
  });
}
