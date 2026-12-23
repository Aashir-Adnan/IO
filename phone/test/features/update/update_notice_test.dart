import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:io_phone/features/update/update_notice.dart';
import 'package:io_phone/features/update/update_state.dart';

import 'update_state_test.dart' show FakeInstaller, FakeSource, MemKv, offer;

void main() {
  late Directory tmp;
  late FakeSource src;
  late FakeInstaller inst;
  late UpdateState st;

  setUp(() {
    tmp = Directory.systemTemp.createTempSync('un');
    src = FakeSource();
    inst = FakeInstaller(tmp);
    st = UpdateState(source: src, installer: inst, kv: MemKv());
  });
  tearDown(() => tmp.deleteSync(recursive: true));

  Future<void> pump(WidgetTester t) => t.pumpWidget(MaterialApp(
      home: Scaffold(body: Column(children: [UpdateNotice(state: st)]))));

  testWidgets('no offer: nothing on screen', (t) async {
    await pump(t);
    await t.runAsync(() => st.check());
    await t.pump();
    expect(find.byKey(const Key('update-notice')), findsNothing);
  });

  testWidgets('offer: notice names the version; Later hides it', (t) async {
    src.next = offer(6, name: '0.2.0');
    await pump(t);
    await t.runAsync(() => st.check());
    await t.pump();
    expect(find.text('Update available · IO 0.2.0'), findsOneWidget);
    await t.tap(find.byKey(const Key('update-later')));
    await t.pumpAndSettle();
    expect(find.byKey(const Key('update-notice')), findsNothing);
  });

  testWidgets('tapping opens the sheet; Install only after the explicit tap', (t) async {
    src.next = offer(6, name: '0.2.0');
    await pump(t);
    await t.runAsync(() => st.check());
    await t.pump();
    await t.tap(find.byKey(const Key('update-notice')));
    await t.pumpAndSettle();
    expect(find.text('IO 0.2.0'), findsOneWidget);
    expect(find.text('You have 0.1.0'), findsOneWidget);
    expect(inst.installs, isEmpty);
    await t.runAsync(() async {
      await t.tap(find.byKey(const Key('update-start')));
      await Future<void>.delayed(const Duration(milliseconds: 50));
    });
    await t.pump();
    expect(inst.installs, hasLength(1));
  });

  testWidgets('no permission: the sheet explains and opens settings', (t) async {
    inst.allowed = false;
    src.next = offer(6);
    await pump(t);
    await t.runAsync(() => st.check());
    await t.pump();
    await t.tap(find.byKey(const Key('update-notice')));
    await t.pumpAndSettle();
    await t.runAsync(() async {
      await t.tap(find.byKey(const Key('update-start')));
      await Future<void>.delayed(const Duration(milliseconds: 50));
    });
    await t.pump();
    expect(find.textContaining('needs your OK'), findsOneWidget);
    await t.tap(find.byKey(const Key('update-allow')));
    expect(inst.settingsOpened, 1);
  });
}
