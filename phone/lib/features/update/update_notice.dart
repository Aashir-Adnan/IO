import 'package:flutter/material.dart';

import 'update_state.dart';

/// "Update available" strip at the top of the app, plus the one sheet behind
/// it. Shows nothing at all unless the paired desktop carries a newer build.
class UpdateNotice extends StatelessWidget {
  final UpdateState state;
  const UpdateNotice({super.key, required this.state});

  @override
  Widget build(BuildContext context) => ListenableBuilder(
      listenable: state,
      builder: (context, _) {
        if (!state.noticeVisible) return const SizedBox.shrink();
        final cs = Theme.of(context).colorScheme;
        final o = state.offer!;
        return Material(
          color: cs.secondaryContainer,
          child: SafeArea(
            bottom: false,
            child: InkWell(
              key: const Key('update-notice'),
              onTap: () => showUpdateSheet(context, state),
              child: Padding(
                padding: const EdgeInsets.fromLTRB(16, 8, 8, 8),
                child: Row(children: [
                  Icon(Icons.system_update_alt, color: cs.onSecondaryContainer, size: 20),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Text('Update available · IO ${o.name}',
                        style: TextStyle(color: cs.onSecondaryContainer)),
                  ),
                  if (state.phase == UpdatePhase.available)
                    TextButton(
                      key: const Key('update-later'),
                      onPressed: state.dismiss,
                      child: const Text('Later'),
                    ),
                ]),
              ),
            ),
          ),
        );
      });
}

Future<void> showUpdateSheet(BuildContext context, UpdateState state) =>
    showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      builder: (_) => UpdateSheet(state: state),
    );

String _mb(int bytes) => '${(bytes / 1e6).toStringAsFixed(bytes < 1e7 ? 1 : 0)} MB';

class UpdateSheet extends StatelessWidget {
  final UpdateState state;
  const UpdateSheet({super.key, required this.state});

  @override
  Widget build(BuildContext context) => ListenableBuilder(
      listenable: state,
      builder: (context, _) {
        final o = state.offer;
        if (o == null) return const SizedBox(height: 120, child: Center(child: Text("You're up to date.")));
        final from = state.current?.name ?? '';
        final t = Theme.of(context).textTheme;
        Widget body;
        switch (state.phase) {
          case UpdatePhase.downloading:
            body = Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              const Text('Getting the update from your computer…'),
              const SizedBox(height: 12),
              LinearProgressIndicator(value: state.progress == 0 ? null : state.progress),
            ]);
          case UpdatePhase.needsPermission:
            body = Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              const Text('The update is ready. Android first needs your OK to let IO install '
                  'its own updates: turn on "Allow from this source" on the next screen, '
                  'then come back. You will still tap Install yourself.'),
              const SizedBox(height: 16),
              FilledButton(
                  key: const Key('update-allow'),
                  onPressed: state.openPermissionSettings,
                  child: const Text('Open Android settings')),
            ]);
          case UpdatePhase.installing:
            body = const Text('Android is asking you to install. Tap Install there. '
                "If you backed out, you can try again from the notice.");
          case UpdatePhase.failed:
            body = Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(state.error ?? "That didn't work."),
              const SizedBox(height: 16),
              OutlinedButton(onPressed: state.retry, child: const Text('Back')),
            ]);
          case UpdatePhase.available:
          case UpdatePhase.none:
            body = Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('Your computer has a newer phone app (${_mb(o.size)}). IO downloads it '
                  'from there, checks it, and hands it to Android, which asks you to tap '
                  'Install. Your chats and tasks stay as they are.'),
              const SizedBox(height: 16),
              Row(children: [
                FilledButton(
                    key: const Key('update-start'),
                    onPressed: state.start,
                    child: const Text('Download & install')),
                const SizedBox(width: 8),
                TextButton(
                    onPressed: () async {
                      await state.dismiss();
                      if (context.mounted) Navigator.of(context).pop();
                    },
                    child: const Text('Later')),
              ]),
            ]);
        }
        return Padding(
          padding: const EdgeInsets.fromLTRB(24, 0, 24, 24),
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('IO ${o.name}', style: t.titleLarge),
            if (from.isNotEmpty) Text('You have $from', style: t.bodySmall),
            const SizedBox(height: 16),
            body,
          ]),
        );
      });
}
