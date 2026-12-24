import 'package:flutter_test/flutter_test.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';
import 'package:io_phone/core/chat_store.dart';
import 'package:io_phone/core/db.dart';
import 'package:io_phone/core/extraction.dart';
import 'package:io_phone/core/llm.dart';
import 'package:io_phone/core/orchestrator.dart';
import 'package:io_phone/core/plan.dart';
import 'dart:async';
import 'package:io_phone/core/stop.dart';
import 'package:io_phone/features/chat/chat_controller.dart';
import 'package:io_phone/features/tasks/tasks_controller.dart';

final now = DateTime.utc(2026, 9, 8, 12, 0);

class ScriptedLlm implements Llm {
  Plan Function(String text, String? context)? decideFn;
  String? seenContext;
  Completer<void>? gate;
  Completer<void>? ackGate;
  @override
  Future<Plan> decide(String u, DateTime n, {String? context}) async {
    seenContext = context;
    await gate?.future; // a model call in flight, until the test lets it finish
    return decideFn!(u, context);
  }

  @override
  Future<Map<String, Object?>> plan(String q, DateTime n, {String? context}) async =>
      {'subqueries': [{'status_filter': ['open']}]};
  @override
  Future<String> phrase(String q, List<Map<String, Object?>> rows, String s, {String? context}) async =>
      'You have ${rows.length} open.';
  @override
  Future<String> acknowledge(String facts, {String? context}) async {
    await ackGate?.future;
    return 'Saved.';
  }
}

Plan storeTask(String title) => Plan([
      Step('store', extraction: ExtractionResult(records: [
        ExtractedRecord(kind: 'task', title: title, duePhrase: 'today', confidence: 0.9)
      ]))
    ]);

void main() {
  sqfliteFfiInit();
  databaseFactory = databaseFactoryFfi;

  test('send appends the user line, runs the turn, appends the reply, notifies', () async {
    final db = await openIoDatabase(inMemory: true);
    addTearDown(db.close);
    final llm = ScriptedLlm()..decideFn = (t, c) => storeTask('call mum');
    final c = ChatController(ChatStore(db, clock: () => now), Orchestrator(db, llm, clock: () => now));
    await c.load();
    var notified = 0;
    c.addListener(() => notified++);

    final f = c.send('remind me to call mum');
    expect(c.busy, isTrue);
    await f;
    expect(c.busy, isFalse);
    expect(c.messages.map((m) => (m.role, m.text)),
        [('user', 'remind me to call mum'), ('assistant', 'Saved.')]);
    expect(notified, greaterThanOrEqualTo(3));
  });

  test('blank input and sending while busy are ignored', () async {
    final db = await openIoDatabase(inMemory: true);
    addTearDown(db.close);
    final llm = ScriptedLlm()..decideFn = (t, c) => storeTask('x');
    final c = ChatController(ChatStore(db, clock: () => now), Orchestrator(db, llm, clock: () => now));
    await c.load();
    await c.send('   ');
    expect(c.messages, isEmpty);
    final first = c.send('one');
    await c.send('two'); // busy: dropped
    await first;
    expect(c.messages.where((m) => m.role == 'user').length, 1);
  });

  test('follow-up turns carry the earlier turns as context', () async {
    final db = await openIoDatabase(inMemory: true);
    addTearDown(db.close);
    final llm = ScriptedLlm()..decideFn = (t, c) => storeTask('x');
    final c = ChatController(ChatStore(db, clock: () => now), Orchestrator(db, llm, clock: () => now));
    await c.load();
    await c.send('first');
    await c.send('second');
    expect(llm.seenContext, contains('you: first'));
    expect(llm.seenContext, isNot(contains('you: second'))); // not its own line twice
  });

  test('history survives a reload and newChat starts empty', () async {
    final db = await openIoDatabase(inMemory: true);
    addTearDown(db.close);
    final llm = ScriptedLlm()..decideFn = (t, c) => storeTask('x');
    final store = ChatStore(db, clock: () => now);
    final c = ChatController(store, Orchestrator(db, llm, clock: () => now));
    await c.load();
    await c.send('hello');
    final again = ChatController(store, Orchestrator(db, llm, clock: () => now));
    await again.load();
    expect(again.messages.length, 2);
    await again.newChat();
    expect(again.messages, isEmpty);
  });

  test('tasks controller lists pending tasks and completing removes one', () async {
    final db = await openIoDatabase(inMemory: true);
    addTearDown(db.close);
    final llm = ScriptedLlm()..decideFn = (t, c) => storeTask('pay rent');
    await Orchestrator(db, llm, clock: () => now).handle('pay rent');
    final t = TasksController(db, clock: () => now);
    await t.load();
    expect(t.tasks.single['title'], 'pay rent');
    var notified = 0;
    t.addListener(() => notified++);
    await t.complete(t.tasks.single['id'] as int);
    expect(t.tasks, isEmpty);
    expect(notified, greaterThan(0));
    expect((await db.query('records')).single['status'], 'done');
  });

  group('Stop', () {
    Future<(ChatController, ScriptedLlm, List<int>, dynamic)> rig(
        {bool desktopUp = true}) async {
      final db = await openIoDatabase(inMemory: true);
      addTearDown(db.close);
      final llm = ScriptedLlm()..decideFn = (t, c) => storeTask('call mum');
      final calls = <int>[];
      final c = ChatController(
          ChatStore(db, clock: () => now), Orchestrator(db, llm, clock: () => now),
          stopDesktop: () async {
        calls.add(1);
        return desktopUp;
      });
      await c.load();
      return (c, llm, calls, db);
    }

    test('stop during a model reply ends the wait, says nothing was changed, writes nothing', () async {
      final (c, llm, calls, db) = await rig();
      llm.gate = Completer<void>();
      final f = c.send('remind me to call mum');
      await Future<void>.delayed(Duration.zero);
      expect(c.busy, isTrue);
      await c.stop();
      await f;
      expect(c.busy, isFalse);
      expect(c.messages.last.text, 'Stopped. Nothing was changed.');
      expect(calls.length, 1);
      llm.gate!.complete(); // the abandoned reply arrives late
      await Future<void>.delayed(const Duration(milliseconds: 20));
      expect(await (db as dynamic).query('records'), isEmpty);
      expect(c.messages.length, 2);
    });

    test('stop after the save, before the reply: the line says what was saved', () async {
      final (c, llm, _, _) = await rig();
      llm.ackGate = Completer<void>();
      final f = c.send('remind me to call mum');
      await Future<void>.delayed(const Duration(milliseconds: 50));
      await c.stop();
      await f;
      final t = c.messages.last.text;
      expect(t, startsWith('Stopped.'));
      expect(t, contains('Saved to memory'));
      expect(t, contains('call mum'));
      expect(t, endsWith('Nothing else was done.'));
    });

    test('desktop unreachable: local wait still stops, with a clear message', () async {
      final (c, llm, calls, _) = await rig(desktopUp: false);
      llm.gate = Completer<void>();
      final f = c.send('hi');
      await Future<void>.delayed(Duration.zero);
      await c.stop();
      await f;
      expect(c.busy, isFalse);
      expect(c.messages.last.text, contains("couldn't reach your desktop to stop it"));
      expect(c.messages.last.text, startsWith('Stopped.'));
      expect(calls.length, 1);
    });

    test('double tap tells the desktop once', () async {
      final (c, llm, calls, _) = await rig();
      llm.gate = Completer<void>();
      final f = c.send('hi');
      await Future<void>.delayed(Duration.zero);
      await Future.wait([c.stop(), c.stop()]);
      await f;
      expect(calls.length, 1);
      expect(c.messages.where((m) => m.role == 'assistant').length, 1);
    });

    test('stop after the reply arrived is a no-op', () async {
      final (c, _, calls, _) = await rig();
      await c.send('remind me to call mum');
      final before = c.messages.length;
      await c.stop();
      expect(calls, isEmpty);
      expect(c.messages.length, before);
      expect(c.messages.last.text, 'Saved.');
    });
  });
}
