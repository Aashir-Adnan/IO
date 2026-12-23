import 'package:flutter/foundation.dart';
import '../../core/chat_store.dart';
import '../../core/orchestrator.dart';
import '../../core/stop.dart';
import 'chat_state.dart';

/// The chat screen's state: the visible messages and whether a turn is in
/// flight. All logic lives in ChatStore/Orchestrator; this only sequences it.
class ChatController extends ChangeNotifier implements ChatState {
  final ChatStore store;
  final Orchestrator orchestrator;

  /// Called after a turn finishes (it may have written memories) — sync pokes here.
  final VoidCallback? onTurnDone;
  /// Tells the desktop to drop the turn's model call (POST /stop).
  final DesktopStop? stopDesktop;
  ChatController(this.store, this.orchestrator, {this.onTurnDone, this.stopDesktop});
  TurnStop? _turn;
  Future<bool>? _desktopStopped;

  @override
  List<ChatMessage> messages = [];
  @override
  bool busy = false;
  int? _conversationId;

  Future<void> load() async {
    _conversationId = await store.ensureActive();
    messages = await store.messages(_conversationId!);
    notifyListeners();
  }

  @override
  Future<void> send(String text) async {
    final t = text.trim();
    if (t.isEmpty || busy) return;
    busy = true;
    final turn = _turn = TurnStop(); // Stop works from the first moment
    notifyListeners(); // the spinner shows the instant the user hits send
    final id = _conversationId ??= await store.ensureActive();
    // context is read before this turn's own line is appended
    final context = await store.contextFor(id);
    await store.append(id, 'user', t);
    messages = await store.messages(id);
    notifyListeners();
    try {
      final run = turn.stopped
          ? Future.value(const TurnResult('answer', ''))
          : orchestrator.handle(t, context: context, stop: turn);
      final r = await Future.any<TurnResult?>([run, turn.whenStopped.then((_) => null)]);
      if (r != null && !turn.stopped) {
        await store.append(id, 'assistant', r.message, kind: r.kind);
      } else {
        // Stopped while waiting: give an in-flight local write a moment to
        // settle so the line says what really happened (no new write starts).
        await run.timeout(const Duration(seconds: 1)).catchError((_) => const TurnResult('answer', ''));
        final reached = await _desktopStopped ?? true;
        await store.append(id, 'assistant',
            stoppedText(turn.notes) + (reached ? '' : '\n\n$desktopUnreachableOnStop'),
            kind: 'answer');
      }
    } finally {
      _turn = null;
      _desktopStopped = null;
      busy = false;
      messages = await store.messages(id);
      notifyListeners();
      onTurnDone?.call();
    }
  }

  @override
  Future<void> stop() async {
    final t = _turn;
    if (t == null || t.stopped) return; // nothing running, or a double tap
    t.stop();
    _desktopStopped = stopDesktop == null ? Future.value(true) : stopDesktop!();
    await _desktopStopped;
  }

  @override
  Future<void> newChat() async {
    _conversationId = await store.newConversation();
    messages = [];
    notifyListeners();
  }
}
