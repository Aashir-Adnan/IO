/// Phone voice input: the phone's mic streamed to the paired desktop's own local
/// Whisper (`/ws/transcribe`, local-first case 11). 16 kHz mono PCM16 goes out as
/// binary frames; `{"type":"partial"|"final","text":...}` comes back. The audio is
/// only ever held in memory on the way — never written to disk, never logged — and
/// goes to the user's own desktop, never a cloud service. The phone has no
/// speech model of its own.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:record/record.dart';

import '../features/chat/voice_input.dart';
import 'home_server.dart';

/// Where PCM16 (16 kHz, mono) comes from. The real one is the phone's mic.
abstract class AudioSource {
  /// Starts capturing; throws [VoiceUnavailable.mic] if the permission is refused.
  Future<Stream<Uint8List>> start();
  Future<void> stop();
}

typedef SocketConnector = Future<WebSocket> Function(String url, Map<String, String> headers);

Future<WebSocket> _connect(String url, Map<String, String> headers) =>
    WebSocket.connect(url, headers: headers).timeout(const Duration(seconds: 5));

class DesktopVoiceBackend implements VoiceBackend {
  final Future<HomeServer?> Function() _home;
  final AudioSource _audio;
  final SocketConnector _connectWs;
  final Duration finalWait;

  DesktopVoiceBackend(this._home, this._audio,
      {SocketConnector? connect, this.finalWait = const Duration(seconds: 20)})
      : _connectWs = connect ?? _connect;

  WebSocket? _ws;
  StreamSubscription<Uint8List>? _micSub;
  StreamSubscription<dynamic>? _wsSub;
  Completer<String>? _final;
  String _last = '';
  bool _closing = false;

  /// ws://host:port/ws/transcribe from the paired http(s) base URL.
  static String wsUrl(String baseUrl) {
    final u = Uri.parse(baseUrl);
    return u.replace(scheme: u.scheme == 'https' ? 'wss' : 'ws', path: '/ws/transcribe').toString();
  }

  @override
  Future<void> start(VoiceListener l) async {
    final h = await _home();
    if (h == null || h.baseUrl.isEmpty) throw const VoiceUnavailable.desktop();
    _closing = false;
    _last = '';
    _final = Completer<String>();
    final mic = await _audio.start(); // may throw VoiceUnavailable.mic
    try {
      _ws = await _connectWs(wsUrl(h.baseUrl), {'authorization': 'Bearer ${h.token}'});
    } catch (_) {
      await _audio.stop();
      throw const VoiceUnavailable.desktop();
    }
    final ws = _ws!;
    _wsSub = ws.listen((m) {
      if (m is! String) return;
      final Map j;
      try {
        j = jsonDecode(m) as Map;
      } catch (_) {
        return;
      }
      switch (j['type']) {
        case 'partial':
          _last = '${j['text'] ?? ''}';
          l.onPartial(_last);
        case 'final':
          _final?.complete('${j['text'] ?? ''}');
        case 'error':
          if (!_closing) l.onError(const VoiceUnavailable.desktop());
      }
    }, onDone: () {
      if (!_closing) l.onError(const VoiceUnavailable.desktop());
      if (_final?.isCompleted == false) _final!.complete(_last);
    }, onError: (_) {
      if (!_closing) l.onError(const VoiceUnavailable.desktop());
    });
    _micSub = mic.listen((chunk) {
      l.onLevel(pcmIsVoiced(chunk));
      try {
        ws.add(chunk);
      } catch (_) {}
    });
  }

  Future<void> _teardown() async {
    _closing = true;
    await _micSub?.cancel();
    _micSub = null;
    try {
      await _audio.stop();
    } catch (_) {}
  }

  Future<void> _close() async {
    final ws = _ws;
    _ws = null;
    await _wsSub?.cancel();
    _wsSub = null;
    try {
      await ws?.close();
    } catch (_) {}
  }

  @override
  Future<String> stop() async {
    await _teardown();
    var text = _last;
    try {
      _ws?.add(jsonEncode({'type': 'end'}));
      text = await _final!.future.timeout(finalWait);
    } catch (_) {
      // the desktop went away or took too long: keep the last interim words
    }
    await _close();
    return text;
  }

  @override
  Future<void> cancel() async {
    await _teardown();
    try {
      _ws?.add(jsonEncode({'type': 'cancel'}));
    } catch (_) {}
    await _close();
  }
}

/// The phone's microphone via the `record` plugin: 16 kHz mono PCM16, streamed.
class MicAudioSource implements AudioSource {
  final AudioRecorder _rec = AudioRecorder();

  @override
  Future<Stream<Uint8List>> start() async {
    if (!await _rec.hasPermission()) throw const VoiceUnavailable.mic();
    try {
      return await _rec.startStream(const RecordConfig(
          encoder: AudioEncoder.pcm16bits, sampleRate: 16000, numChannels: 1));
    } catch (_) {
      throw const VoiceUnavailable.mic();
    }
  }

  @override
  Future<void> stop() async {
    if (await _rec.isRecording()) await _rec.stop();
  }
}
