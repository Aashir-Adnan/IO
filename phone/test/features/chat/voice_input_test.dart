import 'dart:async';
import 'package:flutter_test/flutter_test.dart';
import 'package:io_phone/features/chat/voice_input.dart';

class FakeBox implements TextBox {
  @override
  String text = '';
}

class FakeBackend implements VoiceBackend {
  VoiceListener? l;
  String finalText = '';
  Object? startError;
  var started = 0, stopped = 0, cancelled = 0;

  @override
  Future<void> start(VoiceListener listener) async {
    started++;
    if (startError != null) throw startError!;
    l = listener;
  }

  @override
  Future<String> stop() async {
    stopped++;
    return finalText;
  }

  @override
  Future<void> cancel() async => cancelled++;
}

class _Slow extends FakeBackend {
  final Completer<String> c;
  _Slow(this.c);
  @override
  Future<String> stop() => c.future;
}

void main() {
  late FakeBox box;
  late FakeBackend be;
  late DateTime t;
  late List<String> sent;
  late VoiceInput v;

  setUp(() {
    box = FakeBox();
    be = FakeBackend();
    t = DateTime(2026, 1, 1, 12);
    sent = [];
    v = VoiceInput(be, box, onSend: sent.add, now: () => t);
  });

  void advance(double s) {
    t = t.add(Duration(milliseconds: (s * 1000).round()));
    v.tick();
  }

  test('cancel while the words are being finalised drops them and sends nothing', () async {
    final slow = Completer<String>();
    final b = _Slow(slow);
    final vi = VoiceInput(b, box, onSend: sent.add, now: () => t);
    await vi.start();
    b.l!.onPartial('call mum');
    final sending = vi.sendNow();
    await Future<void>.delayed(Duration.zero);
    expect(vi.phase, VoicePhase.finishing);
    final cancelling = vi.cancel();
    slow.complete('call mum');
    await Future.wait([sending, cancelling]);
    expect(sent, isEmpty);
    expect(box.text, isEmpty);
    expect(b.cancelled, greaterThan(0));
    expect(vi.phase, VoicePhase.idle);
  });

  test('interim words land in the real input field while listening', () async {
    await v.start();
    expect(v.phase, VoicePhase.listening);
    be.l!.onPartial('buy mi');
    expect(box.text, 'buy mi');
    be.l!.onPartial('buy milk and eggs');
    expect(box.text, 'buy milk and eggs');
  });

  test('Stop keeps the text in the box and sends nothing', () async {
    await v.start();
    be.l!.onPartial('call mum');
    be.finalText = 'call mum tomorrow';
    await v.stop();
    expect(v.phase, VoicePhase.idle);
    expect(box.text, 'call mum tomorrow');
    expect(sent, isEmpty);
  });

  test('Send stops and sends once, even when tapped twice', () async {
    await v.start();
    be.finalText = 'remind me at six';
    await Future.wait([v.sendNow(), v.sendNow()]);
    expect(sent, ['remind me at six']);
    expect(be.stopped, 1);
  });

  test('Cancel discards the capture, restores the box and sends nothing', () async {
    box.text = 'earlier words';
    await v.start();
    be.l!.onPartial('something I did not mean');
    await v.cancel();
    expect(box.text, 'earlier words');
    expect(v.phase, VoicePhase.idle);
    expect(sent, isEmpty);
    expect(be.cancelled, 1);
  });

  test('a second capture appends to what is in the box', () async {
    box.text = 'buy milk';
    await v.start();
    be.l!.onPartial('and eggs');
    expect(box.text, 'buy milk and eggs');
    be.finalText = 'and eggs please';
    await v.stop();
    expect(box.text, 'buy milk and eggs please');
  });

  test('edits made after Stop are the new base of the next capture', () async {
    await v.start();
    be.finalText = 'one';
    await v.stop();
    box.text = 'one two'; // the user typed
    await v.start();
    be.l!.onPartial('three');
    expect(box.text, 'one two three');
  });

  test('silence auto-stops 2.5 s after speech, like Stop (text waits)', () async {
    await v.start();
    be.l!.onLevel(true);
    be.l!.onPartial('hello there');
    be.finalText = 'hello there';
    advance(1.0);
    be.l!.onLevel(true); // last voiced chunk
    be.l!.onLevel(false);
    advance(2.4);
    expect(v.phase, VoicePhase.listening);
    advance(0.2); // 2.6 s since the last voiced chunk
    await Future<void>.delayed(Duration.zero);
    expect(v.phase, VoicePhase.idle);
    expect(be.stopped, 1);
    expect(box.text, 'hello there');
    expect(sent, isEmpty);
  });

  test('speech keeps the silence clock from running', () async {
    await v.start();
    be.l!.onLevel(true);
    for (var i = 0; i < 20; i++) {
      advance(1.0);
      be.l!.onLevel(true);
    }
    expect(v.phase, VoicePhase.listening);
  });

  test('silence before anything is said never auto-stops at 2.5 s', () async {
    await v.start();
    advance(2.6);
    advance(2.6);
    expect(v.phase, VoicePhase.listening);
  });

  test('about 8 s with no speech stops and says nothing was heard', () async {
    box.text = 'keep me';
    await v.start();
    advance(7.9);
    expect(v.phase, VoicePhase.listening);
    advance(0.2);
    await Future<void>.delayed(Duration.zero);
    expect(v.phase, VoicePhase.idle);
    expect(v.notice, "Didn't hear anything.");
    expect(box.text, 'keep me');
    expect(sent, isEmpty);
  });

  test('desktop unreachable: a quiet notice, typing still works, no crash', () async {
    be.startError = const VoiceUnavailable.desktop();
    await v.start();
    expect(v.phase, VoicePhase.idle);
    expect(v.notice, 'Voice needs your computer.');
    box.text = 'typed instead';
    expect(box.text, 'typed instead');
  });

  test('denied microphone gives a quiet message', () async {
    be.startError = const VoiceUnavailable.mic();
    await v.start();
    expect(v.phase, VoicePhase.idle);
    expect(v.notice, contains('microphone'));
  });

  test('the desktop dropping mid-capture keeps what was heard and says so', () async {
    await v.start();
    be.l!.onPartial('half a sentence');
    be.l!.onError(const VoiceUnavailable.desktop());
    await Future<void>.delayed(Duration.zero);
    expect(v.phase, VoicePhase.idle);
    expect(box.text, 'half a sentence');
    expect(v.notice, 'Voice needs your computer.');
    expect(sent, isEmpty);
  });

  test('a new capture clears the old notice', () async {
    be.startError = const VoiceUnavailable.desktop();
    await v.start();
    be.startError = null;
    await v.start();
    expect(v.notice, isNull);
  });

  test('pcmIsVoiced: loud samples are speech, quiet ones are not', () {
    List<int> pcm(int amp) => [for (var i = 0; i < 160; i++) i.isEven ? amp : -amp];
    expect(pcmIsVoiced(pcm16Bytes(pcm(6000))), isTrue);
    expect(pcmIsVoiced(pcm16Bytes(pcm(40))), isFalse);
    expect(pcmIsVoiced(pcm16Bytes(const [])), isFalse);
  });
}
