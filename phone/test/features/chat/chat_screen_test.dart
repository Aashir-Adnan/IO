import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:io_phone/core/chat_store.dart';
import 'package:io_phone/features/chat/chat_screen.dart';
import 'package:io_phone/features/chat/chat_state.dart';
import 'package:io_phone/features/chat/voice_input.dart';

class FakeChat extends ChangeNotifier implements ChatState {
  @override
  List<ChatMessage> messages = [];
  @override
  bool busy = false;
  final sent = <String>[];
  var newChats = 0;
  @override
  Future<void> send(String text) async => sent.add(text);
  @override
  Future<void> stop() async => stops++;
  var stops = 0;
  @override
  Future<void> newChat() async => newChats++;
}

Widget host(ChatState s) => MaterialApp(home: ChatScreen(state: s));

void main() {
  voiceTests();
  testWidgets('shows the conversation, user and assistant lines', (tester) async {
    final s = FakeChat()
      ..messages = [
        const ChatMessage(1, 'user', 'what is on today', null),
        const ChatMessage(2, 'assistant', 'Nothing yet.', 'answer'),
      ];
    await tester.pumpWidget(host(s));
    expect(find.text('what is on today'), findsOneWidget);
    expect(find.text('Nothing yet.'), findsOneWidget);
  });

  testWidgets('an empty chat invites the first message', (tester) async {
    await tester.pumpWidget(host(FakeChat()));
    expect(find.textContaining('Tell me something'), findsOneWidget);
  });

  testWidgets('sending passes the text on and clears the field', (tester) async {
    final s = FakeChat();
    await tester.pumpWidget(host(s));
    await tester.enterText(find.byKey(const Key('chat-input')), 'call mum tomorrow');
    await tester.tap(find.byKey(const Key('chat-send')));
    await tester.pump();
    expect(s.sent, ['call mum tomorrow']);
    expect(tester.widget<TextField>(find.byKey(const Key('chat-input'))).controller!.text, isEmpty);
  });

  testWidgets('a blank field sends nothing', (tester) async {
    final s = FakeChat();
    await tester.pumpWidget(host(s));
    await tester.enterText(find.byKey(const Key('chat-input')), '   ');
    await tester.tap(find.byKey(const Key('chat-send')));
    await tester.pump();
    expect(s.sent, isEmpty);
  });

  testWidgets('while a turn runs it says so and the send button is disabled', (tester) async {
    final s = FakeChat()..busy = true;
    await tester.pumpWidget(host(s));
    expect(find.text('Thinking…'), findsOneWidget);
    // Send becomes a Stop icon while the turn runs; tapping it stops the turn.
    expect(find.byKey(const Key('chat-send')), findsNothing);
    expect(find.descendant(of: find.byKey(const Key('chat-stop')), matching: find.byType(Text)),
        findsNothing); // an icon, no extra text
    await tester.tap(find.byKey(const Key('chat-stop')));
    expect(s.stops, 1);
    s.busy = false;
    s.notifyListeners();
    await tester.pump();
    expect(find.byKey(const Key('chat-stop')), findsNothing);
    expect(find.byKey(const Key('chat-send')), findsOneWidget);
  });

  testWidgets('new chat button starts a fresh conversation', (tester) async {
    final s = FakeChat();
    await tester.pumpWidget(host(s));
    await tester.tap(find.byKey(const Key('chat-new')));
    expect(s.newChats, 1);
  });

  testWidgets('rebuilds when the state changes', (tester) async {
    final s = FakeChat();
    await tester.pumpWidget(host(s));
    s.messages = [const ChatMessage(1, 'assistant', 'Saved.', 'ack')];
    s.notifyListeners();
    await tester.pump();
    expect(find.text('Saved.'), findsOneWidget);
  });
}

class _Backend implements VoiceBackend {
  VoiceListener? l;
  String finalText = 'water the plants';
  @override
  Future<void> start(VoiceListener listener) async => l = listener;
  @override
  Future<String> stop() async => finalText;
  @override
  Future<void> cancel() async {}
}

void voiceTests() {
  Widget hostV(ChatState s, VoiceBackend b) =>
      MaterialApp(home: ChatScreen(state: s, voice: b));
  String boxText(WidgetTester t) =>
      t.widget<TextField>(find.byKey(const Key('chat-input'))).controller!.text;

  testWidgets('no voice backend, no mic button', (tester) async {
    await tester.pumpWidget(host(FakeChat()));
    expect(find.byKey(const Key('chat-mic')), findsNothing);
  });

  testWidgets('mic starts, words show in the real field, Stop leaves them for Send', (tester) async {
    final s = FakeChat();
    final b = _Backend();
    await tester.pumpWidget(hostV(s, b));
    await tester.tap(find.byKey(const Key('chat-mic')));
    await tester.pump();
    expect(find.byKey(const Key('voice-stop')), findsOneWidget);
    expect(find.byKey(const Key('voice-send')), findsOneWidget);
    expect(find.byKey(const Key('voice-cancel')), findsOneWidget);
    expect(find.bySemanticsLabel('Stop dictation'), findsOneWidget);
    b.l!.onPartial('water the pla');
    await tester.pump();
    expect(boxText(tester), 'water the pla');
    await tester.tap(find.byKey(const Key('voice-stop')));
    await tester.pump();
    await tester.pump();
    expect(boxText(tester), 'water the plants');
    expect(s.sent, isEmpty);
    expect(find.byKey(const Key('chat-mic')), findsOneWidget);
    await tester.tap(find.byKey(const Key('chat-send')));
    await tester.pump();
    expect(s.sent, ['water the plants']);
  });

  testWidgets('Send while listening sends once and clears the box', (tester) async {
    final s = FakeChat();
    await tester.pumpWidget(hostV(s, _Backend()));
    await tester.tap(find.byKey(const Key('chat-mic')));
    await tester.pump();
    await tester.tap(find.byKey(const Key('voice-send')));
    await tester.pump();
    await tester.pump();
    expect(s.sent, ['water the plants']);
    expect(boxText(tester), isEmpty);
  });

  testWidgets('Cancel clears the interim text and sends nothing', (tester) async {
    final s = FakeChat();
    final b = _Backend();
    await tester.pumpWidget(hostV(s, b));
    await tester.tap(find.byKey(const Key('chat-mic')));
    await tester.pump();
    b.l!.onPartial('never mind');
    await tester.pump();
    await tester.tap(find.byKey(const Key('voice-cancel')));
    await tester.pump();
    await tester.pump();
    expect(boxText(tester), isEmpty);
    expect(s.sent, isEmpty);
  });
}
