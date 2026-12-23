import 'dart:async';

import 'package:flutter/material.dart';
import '../../core/chat_store.dart';
import 'chat_state.dart';
import 'voice_input.dart';

class ChatScreen extends StatefulWidget {
  final ChatState state;

  /// Where live speech comes from (the paired desktop's Whisper). Null: no mic button.
  final VoiceBackend? voice;
  const ChatScreen({super.key, required this.state, this.voice});

  @override
  State<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends State<ChatScreen> {
  final _input = TextEditingController();
  final _scroll = ScrollController();
  VoiceInput? _voice;
  Timer? _tick;

  @override
  void initState() {
    super.initState();
    final b = widget.voice;
    if (b != null) {
      _voice = VoiceInput(b, _ControllerBox(_input), onSend: (_) => _send());
      _tick = Timer.periodic(const Duration(milliseconds: 200), (_) => _voice?.tick());
    }
  }

  void _send() {
    final text = _input.text.trim();
    if (text.isEmpty || widget.state.busy) return;
    _input.clear();
    widget.state.send(text);
  }

  /// Stop the turn, and any dictation still being finalised for it.
  void _stop() {
    if (_voice?.active ?? false) _voice!.cancel();
    widget.state.stop();
  }

  @override
  void dispose() {
    _tick?.cancel();
    _voice?.cancel();
    _voice?.dispose();
    _input.dispose();
    _scroll.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: Listenable.merge([widget.state, if (_voice != null) _voice!]),
      builder: (context, _) {
        final s = widget.state;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (_scroll.hasClients) _scroll.jumpTo(_scroll.position.maxScrollExtent);
        });
        return Scaffold(
          appBar: AppBar(
            title: const Text('IO'),
            actions: [
              IconButton(
                key: const Key('chat-new'),
                tooltip: 'New chat',
                icon: const Icon(Icons.add_comment_outlined),
                onPressed: s.newChat,
              ),
            ],
          ),
          body: Column(
            children: [
              Expanded(
                child: s.messages.isEmpty && !s.busy
                    ? const Center(
                        child: Padding(
                          padding: EdgeInsets.all(32),
                          child: Text('Tell me something to remember, or ask what I know.',
                              textAlign: TextAlign.center),
                        ),
                      )
                    : ListView(
                        controller: _scroll,
                        padding: const EdgeInsets.all(12),
                        children: [
                          for (final m in s.messages) _Bubble(m),
                          if (s.busy) const _Thinking(),
                        ],
                      ),
              ),
              if (_voice?.notice != null)
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 0, 16, 0),
                  child: Semantics(
                    liveRegion: true,
                    child: Text(_voice!.notice!,
                        key: const Key('voice-notice'),
                        style: Theme.of(context).textTheme.bodySmall),
                  ),
                ),
              SafeArea(
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(12, 4, 4, 8),
                  child: Row(
                    children: [
                      Expanded(
                        child: TextField(
                          key: const Key('chat-input'),
                          controller: _input,
                          minLines: 1,
                          maxLines: 5,
                          readOnly: _voice?.active ?? false,
                          textInputAction: TextInputAction.send,
                          onSubmitted: (_) => _send(),
                          decoration: InputDecoration(
                              hintText: (_voice?.listening ?? false) ? 'Listening…' : 'Ask IO anything'),
                        ),
                      ),
                      if (_voice != null && _voice!.active && !s.busy) ..._listeningControls(_voice!)
                      else ...[
                        if (_voice != null)
                          IconButton(
                            key: const Key('chat-mic'),
                            tooltip: 'Dictate',
                            icon: const Icon(Icons.mic_none),
                            constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
                            onPressed: s.busy ? null : _voice!.start,
                          ),
                        if (s.busy)
                          IconButton.filled(
                            key: const Key('chat-stop'),
                            tooltip: 'Stop',
                            icon: const Icon(Icons.stop),
                            constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
                            onPressed: _stop,
                          )
                        else
                          IconButton(
                            key: const Key('chat-send'),
                            tooltip: 'Send',
                            icon: const Icon(Icons.arrow_upward),
                            onPressed: _send,
                          ),
                      ],
                    ],
                  ),
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

/// Stop, Send and Cancel while listening: labelled, 56 px targets.
List<Widget> _listeningControls(VoiceInput v) {
  final finishing = v.phase == VoicePhase.finishing;
  Widget btn(Key k, String label, IconData icon, VoidCallback? onTap, {bool filled = false}) =>
      Semantics(
        button: true,
        label: label,
        excludeSemantics: true,
        child: (filled ? IconButton.filled : IconButton.outlined)(
          key: k,
          tooltip: label,
          icon: Icon(icon),
          constraints: const BoxConstraints(minWidth: 56, minHeight: 56),
          onPressed: onTap,
        ),
      );
  return [
    btn(const Key('voice-cancel'), 'Cancel dictation', Icons.close, finishing ? null : v.cancel),
    const SizedBox(width: 4),
    btn(const Key('voice-stop'), 'Stop dictation', Icons.stop, finishing ? null : v.stop),
    const SizedBox(width: 4),
    btn(const Key('voice-send'), 'Stop and send', Icons.arrow_upward, finishing ? null : v.sendNow,
        filled: true),
  ];
}

class _ControllerBox implements TextBox {
  final TextEditingController c;
  _ControllerBox(this.c);
  @override
  String get text => c.text;
  @override
  set text(String v) => c.value = TextEditingValue(
      text: v, selection: TextSelection.collapsed(offset: v.length));
}

class _Bubble extends StatelessWidget {
  final ChatMessage m;
  const _Bubble(this.m);

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final mine = m.role == 'user';
    final problem = m.kind == 'error' || m.kind == 'gate';
    return Align(
      alignment: mine ? Alignment.centerRight : Alignment.centerLeft,
      child: Container(
        margin: const EdgeInsets.symmetric(vertical: 4),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        constraints: BoxConstraints(maxWidth: MediaQuery.sizeOf(context).width * 0.8),
        decoration: BoxDecoration(
          color: mine
              ? cs.primaryContainer
              : problem ? cs.errorContainer : cs.surfaceContainerHigh,
          borderRadius: BorderRadius.circular(18),
        ),
        child: SelectableText(m.text),
      ),
    );
  }
}

class _Thinking extends StatelessWidget {
  const _Thinking();

  @override
  Widget build(BuildContext context) => const Padding(
        padding: EdgeInsets.symmetric(vertical: 8, horizontal: 4),
        child: Text('Thinking…', style: TextStyle(fontStyle: FontStyle.italic)),
      );
}
