/// Voice input for the chat box: live words in the real input, then Send.
///
/// Pure logic (no Flutter, no plugins) so it is unit-tested: the recogniser is
/// a [VoiceBackend] (the desktop's local Whisper over the paired link, see
/// `core/voice_stream.dart`) and the box is a [TextBox]. Nothing here is a model
/// call — silence is judged from audio level and a clock.
library;

import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';

/// Stops by itself this long after the last voiced chunk, once speech was heard.
const Duration kSilenceStop = Duration(milliseconds: 2500);

/// Stops (saying nothing was heard) this long after starting with no speech.
const Duration kNoSpeechStop = Duration(seconds: 8);

/// Mean absolute amplitude (of 32768) above which a chunk counts as speech.
const int kVoicedLevel = 450;

enum VoicePhase { idle, connecting, listening, finishing }

/// The message box the words are written into (the chat TextField's controller).
abstract class TextBox {
  String get text;
  set text(String value);
}

/// What a backend reports while capturing.
class VoiceListener {
  /// The best full-text estimate of everything said in this capture so far.
  final void Function(String text) onPartial;

  /// Whether the latest audio chunk was loud enough to be speech.
  final void Function(bool voiced) onLevel;

  /// The capture can't go on (desktop gone, mic stopped).
  final void Function(VoiceUnavailable why) onError;
  const VoiceListener(
      {required this.onPartial, required this.onLevel, required this.onError});
}

abstract class VoiceBackend {
  /// Opens the mic and the desktop link; throws [VoiceUnavailable].
  Future<void> start(VoiceListener listener);

  /// Ends the capture and returns the final text of this capture.
  Future<String> stop();

  /// Ends the capture and throws the audio away.
  Future<void> cancel();
}

class VoiceUnavailable implements Exception {
  final String message;
  const VoiceUnavailable(this.message);
  const VoiceUnavailable.desktop() : message = 'Voice needs your computer.';
  const VoiceUnavailable.mic()
      : message = 'Voice needs the microphone — allow it in Android settings, or just type.';
  @override
  String toString() => message;
}

/// Little-endian PCM16 bytes for [samples] (tests and the level check use it).
Uint8List pcm16Bytes(List<int> samples) {
  final b = ByteData(samples.length * 2);
  for (var i = 0; i < samples.length; i++) {
    b.setInt16(i * 2, samples[i], Endian.little);
  }
  return b.buffer.asUint8List();
}

/// True when this PCM16 chunk is loud enough to be someone speaking.
bool pcmIsVoiced(Uint8List pcm) {
  final n = pcm.length ~/ 2;
  if (n == 0) return false;
  final b = ByteData.sublistView(pcm);
  var sum = 0;
  for (var i = 0; i < n; i++) {
    sum += b.getInt16(i * 2, Endian.little).abs();
  }
  return sum / n >= kVoicedLevel;
}

class VoiceInput extends ChangeNotifier {
  final VoiceBackend _backend;
  final TextBox _box;
  final void Function(String text) onSend;
  final DateTime Function() _now;
  final Duration silence;
  final Duration noSpeech;

  VoiceInput(this._backend, this._box,
      {required this.onSend,
      DateTime Function()? now,
      this.silence = kSilenceStop,
      this.noSpeech = kNoSpeechStop})
      : _now = now ?? DateTime.now;

  VoicePhase phase = VoicePhase.idle;

  /// A quiet one-line message ("Voice needs your computer."), or null.
  String? notice;

  String _base = '';
  String _partial = '';
  bool _heard = false;
  late DateTime _startedAt;
  late DateTime _lastVoice;
  Future<void>? _ending;

  bool get listening => phase == VoicePhase.listening;
  bool get active => phase != VoicePhase.idle;

  /// Starts a capture that appends to whatever is in the box.
  Future<void> start() async {
    if (active) return;
    notice = null;
    _base = _box.text;
    _partial = '';
    _heard = false;
    _startedAt = _lastVoice = _now();
    phase = VoicePhase.connecting;
    notifyListeners();
    try {
      await _backend.start(VoiceListener(
        onPartial: _onPartial,
        onLevel: _onLevel,
        onError: _onError,
      ));
    } on VoiceUnavailable catch (e) {
      return _fail(e);
    } catch (_) {
      return _fail(const VoiceUnavailable.desktop());
    }
    if (phase == VoicePhase.connecting) {
      _startedAt = _lastVoice = _now();
      phase = VoicePhase.listening;
      notifyListeners();
    }
  }

  void _fail(VoiceUnavailable e) {
    phase = VoicePhase.idle;
    notice = e.message;
    notifyListeners();
  }

  String _join(String words) {
    final w = words.trim();
    if (w.isEmpty) return _base;
    if (_base.trim().isEmpty) return w;
    return '${_base.trimRight()} $w';
  }

  void _onPartial(String text) {
    if (!active) return;
    _partial = text;
    if (text.trim().isNotEmpty) _heard = true;
    _box.text = _join(text);
    notifyListeners();
  }

  void _onLevel(bool voiced) {
    if (!listening || !voiced) return;
    _heard = true;
    _lastVoice = _now();
  }

  void _onError(VoiceUnavailable why) {
    if (!active) return;
    // Cancelled while the words are being finalised (e.g. the turn's Stop):
    // the capture is dropped and nothing is sent.
    if (_ending != null) {
      _aborted = true;
      unawaited(_backend.cancel().catchError((_) {}));
    }
    _ending ??= () async {
      try {
        await _backend.cancel();
      } catch (_) {}
      phase = VoicePhase.idle;
      notice = why.message;
      _box.text = _join(_partial); // keep what was heard
      notifyListeners();
    }();
  }

  /// Driven by a short periodic timer while [listening]; deterministic in tests.
  void tick() {
    if (!listening || _ending != null) return;
    final now = _now();
    if (_heard) {
      if (now.difference(_lastVoice) >= silence) unawaited(stop());
    } else if (now.difference(_startedAt) >= noSpeech) {
      unawaited(stop(nothingHeardNotice: true));
    }
  }

  /// Stop: the text waits in the box, editable, to be sent by the user.
  Future<void> stop({bool nothingHeardNotice = false}) {
    if (!active) return Future.value();
    return _ending ??= _finish(nothingHeardNotice);
  }

  Future<void> _finish(bool nothingHeardNotice) async {
    phase = VoicePhase.finishing;
    notifyListeners();
    String finalText;
    try {
      finalText = await _backend.stop();
    } catch (_) {
      finalText = _partial; // the link dropped: keep the interim words
    }
    final text = finalText.trim().isEmpty ? _partial : finalText;
    _box.text = _aborted ? _base : _join(text);
    if (nothingHeardNotice && text.trim().isEmpty) notice = "Didn't hear anything.";
    phase = VoicePhase.idle;
    _ending = null;
    notifyListeners();
  }

  /// Send: stop and send in one tap, exactly once.
  Future<void> sendNow() async {
    if (!active) return;
    final already = _sending;
    if (already != null) return already;
    return _sending = () async {
      await stop();
      _sending = null;
      final aborted = _aborted;
      _aborted = false;
      if (!aborted && _box.text.trim().isNotEmpty) onSend(_box.text.trim());
    }();
  }

  Future<void>? _sending;
  bool _aborted = false;

  /// Cancel: stop, throw the capture away, put the box back as it was.
  Future<void> cancel() async {
    if (!active) return;
    // Cancelled while the words are being finalised (e.g. the turn's Stop):
    // the capture is dropped and nothing is sent.
    if (_ending != null) {
      _aborted = true;
      unawaited(_backend.cancel().catchError((_) {}));
    }
    _ending ??= () async {
      try {
        await _backend.cancel();
      } catch (_) {}
      _box.text = _base;
      phase = VoicePhase.idle;
      _ending = null;
      notifyListeners();
    }();
    await _ending;
  }
}
