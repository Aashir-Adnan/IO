import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:io_phone/core/home_server.dart';
import 'package:io_phone/core/secure_store.dart';
import 'package:io_phone/core/web.dart';
import 'package:io_phone/features/pair/pair_screen.dart';

class MemKv implements KeyValueStore {
  final data = <String, String>{};
  @override
  Future<void> write({required String key, required String? value}) async {
    if (value == null) { data.remove(key); } else { data[key] = value; }
  }
  @override
  Future<String?> read({required String key}) async => data[key];
}

const tok = 'Zq3_fixture-token-not-a-secret-0123456789abcd';
final good = 'io-pair:v1?url=${Uri.encodeComponent('http://100.64.0.2:8765')}&token=$tok';

/// A scanner that exposes its callbacks so the test can "show" it codes.
class FakeScanner {
  void Function(String)? onCode;
  void Function(String)? onError;
  Widget build(BuildContext _, void Function(String) c, void Function(String) e) {
    onCode = c;
    onError = e;
    return const SizedBox(key: Key('fake-scanner'));
  }
}

Future<(HomeServerStore, FakeScanner, List<String>)> pump(WidgetTester tester,
    {String checkResult = HomeWebClient.connected, VoidCallback? onManual, String? link}) async {
  final home = HomeServerStore(MemKv());
  final scanner = FakeScanner();
  final calls = <String>[];
  await tester.pumpWidget(MaterialApp(
      home: PairScreen(
          home: home,
          check: () async {
            final h = await home.load();
            calls.add('${h?.baseUrl}|${h?.token}');
            return checkResult;
          },
          scanner: scanner.build,
          onManual: onManual,
          initialLink: link)));
  await tester.pumpAndSettle();
  return (home, scanner, calls);
}

void main() {
  testWidgets('a good code is saved, tested, and reported paired', (tester) async {
    final (home, scanner, calls) = await pump(tester);
    scanner.onCode!(good);
    await tester.pumpAndSettle();
    expect(calls, ['http://100.64.0.2:8765|$tok']);      // tested with what was saved
    final h = await home.load();
    expect(h!.baseUrl, 'http://100.64.0.2:8765');
    expect(h.token, tok);
    expect(find.text('Paired with your desktop.'), findsOneWidget);
    expect(find.byKey(const Key('pair-done')), findsOneWidget);
  });

  testWidgets('a wrong code says so and keeps scanning, saving nothing', (tester) async {
    final (home, scanner, calls) = await pump(tester);
    scanner.onCode!('https://example.com/menu');
    await tester.pumpAndSettle();
    expect(find.textContaining('not an IO pairing code'), findsOneWidget);
    expect(find.byKey(const Key('fake-scanner')), findsOneWidget);
    expect(await home.load(), isNull);
    expect(calls, isEmpty);
    scanner.onCode!(good);                                   // then the right one works
    await tester.pumpAndSettle();
    expect(find.text('Paired with your desktop.'), findsOneWidget);
  });

  testWidgets('a failed connection shows the reason and offers a rescan', (tester) async {
    final (home, scanner, _) = await pump(tester, checkResult: "Reached your desktop, but the token doesn't match.");
    scanner.onCode!(good);
    await tester.pumpAndSettle();
    expect(find.textContaining("token doesn't match"), findsOneWidget);
    expect(find.byKey(const Key('pair-retry')), findsOneWidget);
    expect((await home.load())!.token, tok);                 // kept: fix the network, then Test
    await tester.tap(find.byKey(const Key('pair-retry')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('fake-scanner')), findsOneWidget);
  });

  testWidgets('camera problems are shown with the manual fallback', (tester) async {
    var manual = 0;
    final (_, scanner, _) = await pump(tester, onManual: () => manual++);
    scanner.onError!('IO needs the camera to scan the code.');
    await tester.pumpAndSettle();
    expect(find.text('IO needs the camera to scan the code.'), findsOneWidget);
    await tester.tap(find.byKey(const Key('pair-manual')));
    expect(manual, 1);
  });

  testWidgets('frames after the first good code are ignored', (tester) async {
    final (_, scanner, calls) = await pump(tester);
    scanner.onCode!(good);
    scanner.onCode!(good);
    await tester.pumpAndSettle();
    expect(calls.length, 1);
  });

  group('opened by a link (the desktop\'s "Pair now")', () {
    testWidgets('asks for one tap, then saves, tests and reports paired', (tester) async {
      final (home, _, calls) = await pump(tester, link: good);
      expect(find.byKey(const Key('fake-scanner')), findsNothing);
      expect(find.textContaining('http://100.64.0.2:8765'), findsOneWidget);
      expect(await home.load(), isNull);                     // nothing saved before the tap
      expect(calls, isEmpty);
      await tester.tap(find.byKey(const Key('pair-confirm')));
      await tester.pumpAndSettle();
      expect(calls, ['http://100.64.0.2:8765|$tok']);
      expect((await home.load())!.token, tok);
      expect(find.text('Paired with your desktop.'), findsOneWidget);
    });

    testWidgets('a damaged link shows why and falls back to scanning', (tester) async {
      final (home, _, calls) = await pump(tester, link: 'io-pair:v1?url=nonsense&token=short');
      expect(find.byKey(const Key('pair-confirm')), findsNothing);
      expect(find.byKey(const Key('pair-message')), findsOneWidget);
      expect(find.byKey(const Key('fake-scanner')), findsOneWidget);
      expect(await home.load(), isNull);
      expect(calls, isEmpty);
    });
  });
}
