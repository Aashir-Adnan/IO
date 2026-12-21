import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:io_phone/app.dart';
import 'package:io_phone/core/anthropic_client.dart';
import 'package:io_phone/core/chat_store.dart';
import 'package:io_phone/core/home_server.dart';
import 'package:io_phone/core/pair_link.dart';
import 'package:io_phone/core/secure_store.dart';
import 'package:io_phone/features/chat/chat_state.dart';
import 'package:io_phone/features/pair/pair_screen.dart';
import 'package:io_phone/features/settings/settings_screen.dart';
import 'package:io_phone/features/settings/sync_message.dart';
import 'package:io_phone/features/tasks/tasks_state.dart';
import 'package:io_phone/sync/sync_manager.dart';

class FakeKv implements KeyValueStore {
  final data = <String, String>{};
  @override
  Future<void> write({required String key, required String? value}) async {
    if (value == null) { data.remove(key); } else { data[key] = value; }
  }
  @override
  Future<String?> read({required String key}) async => data[key];
}

class FakeChat extends ChangeNotifier implements ChatState {
  @override
  List<ChatMessage> messages = [];
  @override
  bool busy = false;
  @override
  Future<void> send(String text) async {}
  @override
  Future<void> newChat() async {}
}

class FakeTasks extends ChangeNotifier implements TasksState {
  @override
  List<Map<String, Object?>> tasks = [];
  var loads = 0;
  @override
  Future<void> load() async => loads++;
  @override
  Future<void> complete(int id) async {}
}

class FakeSync extends ChangeNotifier implements SyncState {
  @override
  SyncInfo get info => const SyncInfo(
      configured: true, signedIn: false, syncing: false, signingIn: false);
  @override
  Future<void> signIn() async {}
  @override
  Future<void> signOut() async {}
  @override
  Future<void> syncNow() async {}
}

AppServices services(
    {String? key, int validateStatus = 200, FakeTasks? tasks, bool introSeen = true}) {
  final kv = FakeKv();
  if (key != null) kv.data['anthropic_api_key'] = key;
  if (introSeen) kv.data['intro_seen'] = '1';
  return AppServices(
    secureStore: SecureStore(kv),
    client: AnthropicClient(http: MockClient((r) async => http.Response('{}', validateStatus))),
    chat: FakeChat(),
    tasks: tasks ?? FakeTasks(),
    sync: FakeSync(),
    home: HomeServerStore(FakeKv()),
    homeCheck: () async => 'Connected to your desktop.',
    dispose: () async {},
  );
}

Widget app(AppServices s, {PairLinks? links}) => IoApp(bootstrap: () async => s, links: links ?? FakeLinks());

class FakeLinks implements PairLinks {
  final String? first;
  final ctrl = StreamController<String>.broadcast();
  FakeLinks({this.first});
  @override
  Future<String?> initial() async => first;
  @override
  Stream<String> get stream => ctrl.stream;
}

const _tok = 'Zq3_fixture-token-not-a-secret-0123456789abcd';
final _link = 'io-pair:v1?url=${Uri.encodeComponent('http://100.64.0.2:8765')}&token=$_tok';

void main() {
  group('io-pair: links', () {
    testWidgets('a link that launched the app opens the confirm screen, then pairs', (tester) async {
      final s = services(key: 'sk-ant-x');
      await tester.pumpWidget(app(s, links: FakeLinks(first: _link)));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('pair-confirm')), findsOneWidget);
      await tester.tap(find.byKey(const Key('pair-confirm')));
      await tester.pumpAndSettle();
      expect(find.text('Paired with your desktop.'), findsOneWidget);
      expect((await s.home!.load())!.token, _tok);
    });

    testWidgets('a link arriving while the app is open does the same', (tester) async {
      final links = FakeLinks();
      await tester.pumpWidget(app(services(key: 'sk-ant-x'), links: links));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('pair-confirm')), findsNothing);
      links.ctrl.add(_link);
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('pair-confirm')), findsOneWidget);
    });

    test('only io-pair links are offered to the pairing screen', () {
      expect(isPairLink(_link), isTrue);
      expect(isPairLink('https://example.com'), isFalse);
      expect(isPairLink(null), isFalse);
    });
  });

  testWidgets('without a stored key the first screen is the API key prompt', (tester) async {
    await tester.pumpWidget(app(services()));
    await tester.pumpAndSettle();
    expect(find.text('Enter your Anthropic API key'), findsOneWidget);
  });

  testWidgets('a valid key moves on to the home screen', (tester) async {
    final s = services();
    await tester.pumpWidget(app(s));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), 'sk-ant-good');
    await tester.tap(find.text('Continue'));
    await tester.pumpAndSettle();
    expect(find.byType(NavigationBar), findsOneWidget);
    expect(await s.secureStore.getApiKey(), 'sk-ant-good');
  });

  testWidgets('with a key it opens straight on chat, with three destinations', (tester) async {
    await tester.pumpWidget(app(services(key: 'sk-ant-x')));
    await tester.pumpAndSettle();
    expect(find.text('Tell me something to remember, or ask what I know.'), findsOneWidget);
    for (final label in ['Chat', 'Tasks', 'Settings']) {
      expect(find.descendant(of: find.byType(NavigationBar), matching: find.text(label)), findsOneWidget);
    }
  });

  testWidgets('opening Tasks refreshes the list (a chat turn may have added one)', (tester) async {
    final tasks = FakeTasks();
    await tester.pumpWidget(app(services(key: 'sk-ant-x', tasks: tasks)));
    await tester.pumpAndSettle();
    final before = tasks.loads;
    await tester.tap(find.descendant(of: find.byType(NavigationBar), matching: find.text('Tasks')));
    await tester.pumpAndSettle();
    expect(tasks.loads, greaterThan(before));
    expect(find.text('Nothing pending'), findsOneWidget);
  });

  testWidgets('removing the key from Settings returns to the key prompt', (tester) async {
    final s = services(key: 'sk-ant-x');
    await tester.pumpWidget(app(s));
    await tester.pumpAndSettle();
    await tester.tap(find.descendant(of: find.byType(NavigationBar), matching: find.text('Settings')));
    await tester.pumpAndSettle();
    expect(find.textContaining('API key saved'), findsOneWidget);
    await tester.tap(find.byKey(const Key('remove-key')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Remove'));   // confirm dialog
    await tester.pumpAndSettle();
    expect(find.text('Enter your Anthropic API key'), findsOneWidget);
    expect(await s.secureStore.getApiKey(), isNull);
  });

  group('first-run intro', () {
    Future<void> next(WidgetTester tester) async {
      await tester.tap(find.byKey(const Key('intro-next')));
      await tester.pumpAndSettle();
    }

    testWidgets('a fresh install walks through the intro, the key and the tips', (tester) async {
      final s = services(introSeen: false);
      await tester.pumpWidget(app(s));
      await tester.pumpAndSettle();
      expect(find.text('This is IO'), findsOneWidget);
      await next(tester);
      expect(find.text('Works with your desktop'), findsOneWidget);
      await next(tester);
      expect(find.text('Pair with your desktop'), findsOneWidget);
      await next(tester);                                   // "Not now"
      expect(find.text('Enter your Anthropic API key'), findsOneWidget);
      expect(find.byKey(const Key('intro-next')), findsNothing);   // the key gates the rest
      await tester.enterText(find.byType(TextField), 'sk-ant-good');
      await tester.tap(find.text('Continue'));
      await tester.pumpAndSettle();
      expect(find.text('A few tips'), findsOneWidget);
      await tester.tap(find.text('Start'));
      await tester.pumpAndSettle();
      expect(find.byType(NavigationBar), findsOneWidget);
      expect(await s.secureStore.getApiKey(), 'sk-ant-good');
      expect(await s.intro.seen(), isTrue);
    });

    testWidgets('skip still asks for the key when there is none', (tester) async {
      await tester.pumpWidget(app(services(introSeen: false)));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('intro-skip')));
      await tester.pumpAndSettle();
      expect(find.text('Enter your Anthropic API key'), findsOneWidget);
    });

    testWidgets('the pair step opens the pairing route', (tester) async {
      await tester.pumpWidget(app(services(introSeen: false)));
      await tester.pumpAndSettle();
      await next(tester);
      await next(tester);
      await tester.tap(find.byKey(const Key('intro-pair')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 600));   // the camera view never settles
      expect(find.text('Pair with desktop'), findsWidgets);
      expect(find.byType(PairScreen), findsOneWidget);
    });

    testWidgets('Settings replays the intro, without the key step', (tester) async {
      final s = services(key: 'sk-ant-x');
      await tester.pumpWidget(app(s));
      await tester.pumpAndSettle();
      await tester.tap(find.descendant(of: find.byType(NavigationBar), matching: find.text('Settings')));
      await tester.pumpAndSettle();
      await tester.scrollUntilVisible(find.byKey(const Key('replay-intro')), 200,
          scrollable: find.descendant(
              of: find.byType(SettingsScreen), matching: find.byType(Scrollable)).first);
      await tester.tap(find.byKey(const Key('replay-intro')));
      await tester.pumpAndSettle();
      expect(find.text('This is IO'), findsOneWidget);
      for (var i = 0; i < 3; i++) { await next(tester); }
      expect(find.text('A few tips'), findsOneWidget);   // straight past the key
      await tester.tap(find.text('Start'));
      await tester.pumpAndSettle();
      expect(find.byType(NavigationBar), findsOneWidget);
    });
  });
}
