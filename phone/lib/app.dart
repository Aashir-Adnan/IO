import 'dart:async';

import 'package:flutter/material.dart';
import 'core/anthropic_client.dart';
import 'core/secure_store.dart';
import 'features/chat/chat_screen.dart';
import 'features/chat/chat_state.dart';
import 'features/onboarding/api_key_screen.dart';
import 'features/onboarding/intro_screen.dart';
import 'features/onboarding/intro_store.dart';
import 'features/pair/pair_screen.dart';
import 'features/settings/settings_screen.dart';
import 'features/tasks/tasks_screen.dart';
import 'core/home_server.dart';
import 'core/pair_link.dart';
import 'features/chat/voice_input.dart';
import 'features/tasks/tasks_state.dart';
import 'sync/sync_manager.dart';

/// Everything the screens need, built once at startup (see bootstrap.dart);
/// tests hand in fakes.
class AppServices {
  final SecureStore secureStore;
  final AnthropicClient client;
  final ChatState chat;
  final TasksState tasks;
  final SyncState sync;
  final HomeServerStore? home;
  /// Live dictation through the paired desktop; null (tests) hides the mic.
  final VoiceBackend? voice;
  final Future<String> Function()? homeCheck;
  final Future<void> Function() dispose;
  AppServices({
    required this.secureStore, required this.client, required this.chat,
    required this.tasks, required this.sync, required this.dispose,
    this.home, this.homeCheck, this.voice,
  });

  Future<bool> hasKey() async => (await secureStore.getApiKey())?.isNotEmpty ?? false;

  /// The first-run intro flag, kept beside the key.
  IntroStore get intro => IntroStore(secureStore.kv);
}

class IoApp extends StatelessWidget {
  final Future<AppServices> Function() bootstrap;
  /// `io-pair:` links from Android (tests hand in a fake).
  final PairLinks? links;
  const IoApp({super.key, required this.bootstrap, this.links});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'IO',
      theme: ThemeData(
          useMaterial3: true, brightness: Brightness.dark,
          colorSchemeSeed: const Color(0xFF9184D9)),
      home: _Root(bootstrap: bootstrap, links: links ?? ChannelPairLinks()),
    );
  }
}

class BootScreen extends StatelessWidget {
  const BootScreen({super.key});
  @override
  Widget build(BuildContext context) =>
      const Scaffold(body: Center(child: CircularProgressIndicator()));
}

class _Root extends StatefulWidget {
  final Future<AppServices> Function() bootstrap;
  final PairLinks links;
  const _Root({required this.bootstrap, required this.links});
  @override
  State<_Root> createState() => _RootState();
}

class _RootState extends State<_Root> {
  AppServices? _s;
  bool? _hasKey;
  bool? _introSeen;
  String? _waitingLink;           // arrived before services were ready
  StreamSubscription<String>? _linkSub;

  @override
  void initState() {
    super.initState();
    _linkSub = widget.links.stream.listen(_onLink);
    widget.links.initial().then((l) { if (l != null) _onLink(l); });
    _boot();
  }

  /// One tap on the desktop's "Pair now" lands here: open the pairing screen
  /// with the link (it asks for a confirming tap before saving anything).
  void _onLink(String link) {
    final s = _s;
    if (s == null) { _waitingLink = link; return; }
    final home = s.home, check = s.homeCheck;
    if (home == null || check == null || !mounted) return;
    Navigator.of(context).push(MaterialPageRoute(
        builder: (ctx) => PairScreen(home: home, check: check, initialLink: link,
            onManual: () => Navigator.of(ctx).pop())));
  }

  Future<void> _boot() async {
    final s = await widget.bootstrap();
    final has = await s.hasKey();
    final seen = await s.intro.seen();
    if (mounted) setState(() { _s = s; _hasKey = has; _introSeen = seen; });
    final w = _waitingLink;
    if (w != null && mounted) {
      _waitingLink = null;
      WidgetsBinding.instance.addPostFrameCallback((_) => _onLink(w));
    }
  }

  Future<void> _introDone() async {
    final s = _s!;
    await s.intro.markSeen();
    final has = await s.hasKey();
    if (mounted) setState(() { _introSeen = true; _hasKey = has; });
  }

  @override
  void dispose() {
    _linkSub?.cancel();
    _s?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final s = _s;
    if (s == null || _hasKey == null || _introSeen == null) return const BootScreen();
    if (!_introSeen!) {
      return IntroScreen(
        needsKey: !_hasKey!, store: s.secureStore, client: s.client, onDone: _introDone,
        onPair: s.home == null || s.homeCheck == null ? null : () => Navigator.of(context).push(
            MaterialPageRoute(builder: (ctx) => PairScreen(
                home: s.home!, check: s.homeCheck!, onManual: () => Navigator.of(ctx).pop()))),
      );
    }
    if (!_hasKey!) {
      return ApiKeyScreen(
        store: s.secureStore, client: s.client,
        onDone: () => setState(() => _hasKey = true),
      );
    }
    return HomeScreen(
      services: s,
      onKeyRemoved: () => setState(() => _hasKey = false),
      onReplayIntro: () => setState(() => _introSeen = false),
    );
  }
}

class HomeScreen extends StatefulWidget {
  final AppServices services;
  final VoidCallback onKeyRemoved;
  final VoidCallback? onReplayIntro;
  const HomeScreen(
      {super.key, required this.services, required this.onKeyRemoved, this.onReplayIntro});
  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  int _tab = 0;

  @override
  Widget build(BuildContext context) {
    final s = widget.services;
    return Scaffold(
      body: IndexedStack(index: _tab, children: [
        ChatScreen(state: s.chat, voice: s.voice),
        TasksScreen(state: s.tasks),
        SettingsScreen(store: s.secureStore, sync: s.sync, home: s.home,
            homeCheck: s.homeCheck, onKeyRemoved: widget.onKeyRemoved,
            onReplayIntro: widget.onReplayIntro),
      ]),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: (i) {
          setState(() => _tab = i);
          if (i == 1) s.tasks.load(); // a chat turn may have added or closed one
        },
        destinations: const [
          NavigationDestination(icon: Icon(Icons.chat_bubble_outline), label: 'Chat'),
          NavigationDestination(icon: Icon(Icons.checklist), label: 'Tasks'),
          NavigationDestination(icon: Icon(Icons.settings_outlined), label: 'Settings'),
        ],
      ),
    );
  }
}
