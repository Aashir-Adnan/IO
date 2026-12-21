import 'package:flutter/material.dart';
import '../../core/anthropic_client.dart';
import '../../core/secure_store.dart';
import 'api_key_screen.dart';

/// First-run intro: what IO is, that it works with your desktop, pairing,
/// the Anthropic key (only when there is none), and a few tips. Fixed copy.
/// Settings → Replay intro shows it again (with a key, the key page is left out).
class IntroScreen extends StatefulWidget {
  final bool needsKey;
  final SecureStore store;
  final AnthropicClient client;
  final VoidCallback onDone;

  /// Opens the QR PairScreen (the host builds it from its services); the
  /// Pair button is hidden when null.
  final VoidCallback? onPair;
  const IntroScreen({
    super.key, required this.needsKey, required this.store,
    required this.client, required this.onDone, this.onPair,
  });

  @override
  State<IntroScreen> createState() => _IntroScreenState();
}

enum _Page { what, desktop, pair, key, tips }

class _IntroScreenState extends State<IntroScreen> {
  final _pager = PageController();
  late final List<_Page> _pages = [
    _Page.what, _Page.desktop, _Page.pair,
    if (widget.needsKey) _Page.key,
    _Page.tips,
  ];
  int _i = 0;

  @override
  void dispose() {
    _pager.dispose();
    super.dispose();
  }

  void _go(int i) {
    setState(() => _i = i);
    _pager.animateToPage(i,
        duration: MediaQuery.of(context).disableAnimations
            ? const Duration(milliseconds: 1)
            : const Duration(milliseconds: 280),
        curve: Curves.easeOutCubic);
  }

  void _next() => _i == _pages.length - 1 ? widget.onDone() : _go(_i + 1);

  // Skip jumps to the key when one is still needed; otherwise it finishes.
  void _skip() {
    final k = _pages.indexOf(_Page.key);
    k >= 0 && _i < k ? _go(k) : widget.onDone();
  }

  Widget _page(_Page p) {
    switch (p) {
      case _Page.what:
        return const _Text(
          title: 'This is IO',
          body: 'A personal assistant that remembers what you tell it. '
              'Your memories stay on this phone.',
          icon: Icons.auto_awesome,
        );
      case _Page.desktop:
        return const _Text(
          title: 'Works with your desktop',
          body: 'IO on your phone works with IO on your computer. Your desktop '
              'looks things up on the web for the phone, and memory can sync '
              'through your own Google Drive.',
          icon: Icons.computer,
        );
      case _Page.pair:
        return _Text(
          title: 'Pair with your desktop',
          body: 'Open IO on your computer and show its pairing code, then scan '
              'it with this phone. You can also do this later in Settings.',
          icon: Icons.qr_code_scanner,
          action: widget.onPair == null ? null : FilledButton.icon(
            key: const Key('intro-pair'),
            onPressed: widget.onPair,
            icon: const Icon(Icons.qr_code_scanner),
            label: const Text('Pair with desktop'),
          ),
        );
      case _Page.key:
        return Padding(
          padding: const EdgeInsets.all(24),
          child: ApiKeyForm(
            store: widget.store, client: widget.client,
            note: 'IO on your phone uses your own Anthropic key. '
                'It stays in this phone\'s secure keystore.',
            onSaved: () => _go(_i + 1),
          ),
        );
      case _Page.tips:
        return const _Tips();
    }
  }

  @override
  Widget build(BuildContext context) {
    final page = _pages[_i];
    final last = _i == _pages.length - 1;
    return Scaffold(
      body: SafeArea(
        child: Column(children: [
          Expanded(
            child: PageView(
              controller: _pager,
              physics: const NeverScrollableScrollPhysics(), // buttons only: the key gates the tips
              children: [for (final p in _pages) _page(p)],
            ),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 8, 16, 16),
            child: Row(children: [
              if (page != _Page.key && !last)
                TextButton(key: const Key('intro-skip'), onPressed: _skip, child: const Text('Skip')),
              if (_i > 0)
                TextButton(
                    key: const Key('intro-back'),
                    onPressed: () => _go(_i - 1),
                    child: const Text('Back')),
              const Spacer(),
              _Dots(count: _pages.length, index: _i),
              const Spacer(),
              if (page != _Page.key)
                FilledButton(
                  key: const Key('intro-next'),
                  onPressed: _next,
                  child: Text(last ? 'Start' : page == _Page.pair ? 'Not now' : 'Next'),
                ),
            ]),
          ),
        ]),
      ),
    );
  }
}

class _Text extends StatelessWidget {
  final String title;
  final String body;
  final IconData icon;
  final Widget? action;
  const _Text({required this.title, required this.body, required this.icon, this.action});

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.all(24),
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, size: 40, color: Theme.of(context).colorScheme.primary),
          const SizedBox(height: 20),
          Text(title, style: t.headlineSmall),
          const SizedBox(height: 12),
          Text(body, style: t.bodyLarge),
          if (action != null) ...[const SizedBox(height: 24), action!],
        ],
      ),
    );
  }
}

class _Tips extends StatelessWidget {
  const _Tips();

  static const _tips = [
    (Icons.edit_note, 'Tell IO things as they happen, then ask about them later.'),
    (Icons.checklist, 'Say “remind me to…” to add a task. They show under Tasks.'),
    (Icons.public, 'Ask about news or a quick fact, and your desktop looks it up.'),
    (Icons.settings_outlined, 'Settings has sync, your desktop, and this intro again.'),
  ];

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.all(24),
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('A few tips', style: t.headlineSmall),
          const SizedBox(height: 16),
          for (final (icon, text) in _tips)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 8),
              child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Icon(icon, color: Theme.of(context).colorScheme.primary),
                const SizedBox(width: 14),
                Expanded(child: Text(text, style: t.bodyLarge)),
              ]),
            ),
        ],
      ),
    );
  }
}

class _Dots extends StatelessWidget {
  final int count;
  final int index;
  const _Dots({required this.count, required this.index});

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return Semantics(
      label: 'Page ${index + 1} of $count',
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        for (var i = 0; i < count; i++)
          Container(
            width: 7, height: 7, margin: const EdgeInsets.symmetric(horizontal: 3),
            decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: i == index ? cs.primary : cs.onSurface.withValues(alpha: .25)),
          ),
      ]),
    );
  }
}
