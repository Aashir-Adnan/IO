import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:io_phone/app.dart';
import 'package:io_phone/core/chat_store.dart';
import 'package:io_phone/core/home_server.dart';
import 'package:io_phone/core/pair_link.dart';
import 'package:io_phone/core/secure_store.dart';
import 'package:io_phone/features/chat/chat_state.dart';
import 'package:io_phone/features/pair/pair_screen.dart';
import 'package:io_phone/features/settings/settings_screen.dart';
import 'package:io_phone/features/settings/sync_message.dart';
import 'package:io_phone/features/tasks/tasks_state.dart';
import 'package:io_phone/features/update/update_state.dart';
import '../features/update/update_state_test.dart' show FakeInstaller, FakeSource, offer;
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
  Future<void> stop() async => stops++;
  var stops = 0;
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

AppServices services({FakeTasks? tasks, bool introSeen = true, UpdateState? update}) {
  final kv = FakeKv();
  if (introSeen) kv.data['intro_seen'] = '1';
  return AppServices(
    secureStore: SecureStore(kv),
    chat: FakeChat(),
    tasks: tasks ?? FakeTasks(),
    sync: FakeSync(),
    home: HomeServerStore(FakeKv()),
    homeCheck: () async => 'Connected to your desktop.',
    update: update,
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
  group('phone update notice', () {
    testWidgets('the home screen checks on start and shows the notice when the desktop is newer', (tester) async {
      final tmp = Directory.systemTemp.createTempSync('app-upd');
      addTearDown(() => tmp.deleteSync(recursive: true));
      final src = FakeSource()..next = offer(6, name: '0.2.0');
      final u = UpdateState(source: src, installer: FakeInstaller(tmp), kv: FakeKv());
      await tester.pumpWidget(app(services(update: u)));
      await tester.pumpAndSettle();
      expect(find.text('Update available · IO 0.2.0'), findsOneWidget);
      expect(src.fetches, 1);
    });

    testWidgets('an unpaired phone (no offer) shows nothing', (tester) async {
      final tmp = Directory.systemTemp.createTempSync('app-upd');
      addTearDown(() => tmp.deleteSync(recursive: true));
      final u = UpdateState(source: FakeSource(), installer: FakeInstaller(tmp), kv: FakeKv());
      await tester.pumpWidget(app(services(update: u)));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('update-notice')), findsNothing);
    });
  });

  group('io-pair: links', () {
    testWidgets('a link that launched the app opens the confirm screen, then pairs', (tester) async {
      final s = services();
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
      await tester.pumpWidget(app(services(), links: links));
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

  testWidgets('there is no API key prompt: it opens straight on chat', (tester) async {
    await tester.pumpWidget(app(services()));
    await tester.pumpAndSettle();
    expect(find.textContaining('API key'), findsNothing);
    expect(find.byType(NavigationBar), findsOneWidget);
  });

  testWidgets('it opens on chat, with three destinations', (tester) async {
    await tester.pumpWidget(app(services()));
    await tester.pumpAndSettle();
    expect(find.text('Tell me something to remember, or ask what I know.'), findsOneWidget);
    for (final label in ['Chat', 'Tasks', 'Settings']) {
      expect(find.descendant(of: find.byType(NavigationBar), matching: find.text(label)), findsOneWidget);
    }
  });

  testWidgets('opening Tasks refreshes the list (a chat turn may have added one)', (tester) async {
    final tasks = FakeTasks();
    await tester.pumpWidget(app(services(tasks: tasks)));
    await tester.pumpAndSettle();
    final before = tasks.loads;
    await tester.tap(find.descendant(of: find.byType(NavigationBar), matching: find.text('Tasks')));
    await tester.pumpAndSettle();
    expect(tasks.loads, greaterThan(before));
    expect(find.text('Nothing pending'), findsOneWidget);
  });

  testWidgets('Settings has no key to manage', (tester) async {
    await tester.pumpWidget(app(services()));
    await tester.pumpAndSettle();
    await tester.tap(find.descendant(of: find.byType(NavigationBar), matching: find.text('Settings')));
    await tester.pumpAndSettle();
    expect(find.textContaining('API key'), findsNothing);
    expect(find.byKey(const Key('remove-key')), findsNothing);
  });

  group('first-run intro', () {
    Future<void> next(WidgetTester tester) async {
      await tester.tap(find.byKey(const Key('intro-next')));
      await tester.pumpAndSettle();
    }

    testWidgets('a fresh install walks through the intro, pairing and the tips', (tester) async {
      final s = services(introSeen: false);
      await tester.pumpWidget(app(s));
      await tester.pumpAndSettle();
      expect(find.text('This is IO'), findsOneWidget);
      await next(tester);
      expect(find.text('Works with your desktop'), findsOneWidget);
      await next(tester);
      expect(find.text('Pair with your desktop'), findsOneWidget);
      await next(tester);                                   // "Not now"
      expect(find.text('A few tips'), findsOneWidget);
      await tester.tap(find.text('Start'));
      await tester.pumpAndSettle();
      expect(find.byType(NavigationBar), findsOneWidget);
      expect(await s.intro.seen(), isTrue);
    });

    testWidgets('skip finishes the intro', (tester) async {
      final s = services(introSeen: false);
      await tester.pumpWidget(app(s));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('intro-skip')));
      await tester.pumpAndSettle();
      expect(find.byType(NavigationBar), findsOneWidget);
      expect(await s.intro.seen(), isTrue);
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

    testWidgets('Settings replays the intro', (tester) async {
      final s = services();
      await tester.pumpWidget(app(s));
      await tester.pumpAndSettle();
      await tester.tap(find.descendant(of: find.byType(NavigationBar), matching: find.text('Settings')));
      await tester.pumpAndSettle();
      await tester.scrollUntilVisible(find.byKey(const Key('replay-intro')), 200,
          scrollable: find.descendant(
              of: find.byType(SettingsScreen), matching: find.byType(Scrollable)).first);
      await tester.ensureVisible(find.byKey(const Key('replay-intro')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('replay-intro')));
      await tester.pumpAndSettle();
      expect(find.text('This is IO'), findsOneWidget);
      for (var i = 0; i < 3; i++) { await next(tester); }
      expect(find.text('A few tips'), findsOneWidget);
      await tester.tap(find.text('Start'));
      await tester.pumpAndSettle();
      expect(find.byType(NavigationBar), findsOneWidget);
    });
  });
}
