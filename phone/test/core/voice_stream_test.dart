import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:io_phone/core/home_server.dart';
import 'package:io_phone/core/voice_stream.dart';
import 'package:io_phone/features/chat/voice_input.dart';

class FakeMic implements AudioSource {
  final ctl = StreamController<Uint8List>();
  var stopped = 0;
  Object? denied;
  @override
  Future<Stream<Uint8List>> start() async {
    if (denied != null) throw denied!;
    return ctl.stream;
  }

  @override
  Future<void> stop() async => stopped++;
}

/// A stand-in for the desktop's /ws/transcribe.
class FakeDesktop {
  late HttpServer server;
  final frames = <Uint8List>[];
  final texts = <String>[];
  String? auth;
  var closed = false;
  WebSocket? sock;

  Future<void> start() async {
    server = await HttpServer.bind('127.0.0.1', 0);
    server.listen((req) async {
      auth = req.headers.value('authorization');
      final ws = sock = await WebSocketTransformer.upgrade(req);
      ws.listen((m) {
        if (m is List<int>) {
          frames.add(Uint8List.fromList(m));
          ws.add(jsonEncode({'type': 'partial', 'text': 'hello wor'}));
        } else if (m is String) {
          texts.add(m);
          if (m.contains('"end"')) ws.add(jsonEncode({'type': 'final', 'text': 'hello world'}));
        }
      }, onDone: () => closed = true);
    });
  }

  String get base => 'http://127.0.0.1:${server.port}';
}

class Rec {
  final partials = <String>[];
  final levels = <bool>[];
  final errors = <VoiceUnavailable>[];
  VoiceListener get l => VoiceListener(
      onPartial: partials.add, onLevel: levels.add, onError: errors.add);
}

Future<void> until(bool Function() f) async {
  for (var i = 0; i < 100 && !f(); i++) {
    await Future<void>.delayed(const Duration(milliseconds: 20));
  }
}

void main() {
  late FakeDesktop desk;
  late FakeMic mic;
  late Rec rec;
  late DesktopVoiceBackend be;

  setUp(() async {
    desk = FakeDesktop();
    await desk.start();
    mic = FakeMic();
    rec = Rec();
    be = DesktopVoiceBackend(
        () async => HomeServer(desk.base, 's3cret'), mic);
  });
  tearDown(() => desk.server.close(force: true));

  test('wsUrl swaps the scheme and points at /ws/transcribe', () {
    expect(DesktopVoiceBackend.wsUrl('http://100.64.0.2:8765'), 'ws://100.64.0.2:8765/ws/transcribe');
    expect(DesktopVoiceBackend.wsUrl('https://x.example'), 'wss://x.example/ws/transcribe');
  });

  test('streams PCM with the bearer token; partials and the final come back', () async {
    await be.start(rec.l);
    mic.ctl.add(pcm16Bytes(List.filled(1600, 5000)));
    await until(() => rec.partials.isNotEmpty);
    expect(desk.auth, 'Bearer s3cret');
    expect(desk.frames.single.length, 3200);
    expect(rec.partials.single, 'hello wor');
    expect(rec.levels.single, isTrue);
    expect(await be.stop(), 'hello world');
    expect(mic.stopped, 1);
    expect(desk.texts.single, contains('end'));
  });

  test('cancel tells the desktop to discard and returns no text', () async {
    await be.start(rec.l);
    await be.cancel();
    await until(() => desk.texts.isNotEmpty);
    expect(desk.texts.single, contains('cancel'));
    expect(mic.stopped, 1);
  });

  test('no home server paired: voice needs your computer', () async {
    final b = DesktopVoiceBackend(() async => null, mic);
    expect(() => b.start(rec.l), throwsA(isA<VoiceUnavailable>()));
  });

  test('desktop unreachable: voice needs your computer, mic released', () async {
    final b = DesktopVoiceBackend(() async => const HomeServer('http://127.0.0.1:1', ''), mic);
    await expectLater(b.start(rec.l),
        throwsA(isA<VoiceUnavailable>().having((e) => e.message, 'message', 'Voice needs your computer.')));
    expect(mic.stopped, 1);
  });

  test('microphone refused is reported as such', () async {
    mic.denied = const VoiceUnavailable.mic();
    await expectLater(be.start(rec.l),
        throwsA(isA<VoiceUnavailable>().having((e) => e.message, 'message', contains('microphone'))));
  });

  test('the desktop dropping mid-capture is reported, not thrown', () async {
    await be.start(rec.l);
    await desk.sock!.close(); // the desktop goes away
    await until(() => rec.errors.isNotEmpty);
    expect(rec.errors.single.message, 'Voice needs your computer.');
    await be.cancel();
  });
}
