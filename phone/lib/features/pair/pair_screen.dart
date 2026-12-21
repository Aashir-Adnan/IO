import 'package:flutter/material.dart';

import '../../core/home_server.dart';
import '../../core/pairing.dart';
import '../../core/web.dart';
import 'camera_scanner.dart';

/// Builds the live scanner: calls [onCode] for each QR read, [onError] when the
/// camera can't be used. Tests hand in a fake.
typedef ScannerBuilder = Widget Function(
    BuildContext context, void Function(String code) onCode, void Function(String message) onError);

Widget _cameraScanner(BuildContext _, void Function(String) onCode, void Function(String) onError) =>
    CameraQrScanner(onCode: onCode, onError: onError);

/// Scan the QR from the desktop's Settings → Pair phone: parse and validate it,
/// save address + token in the keystore, then test the connection. Pops `true`
/// once paired. Its own route so onboarding can link here too:
///
///     Navigator.push(context, MaterialPageRoute(builder: (_) =>
///         PairScreen(home: services.home!, check: services.homeCheck!)));
class PairScreen extends StatefulWidget {
  final HomeServerStore home;
  final Future<String> Function() check;
  final ScannerBuilder scanner;
  /// Shown as "Enter manually instead" when set (e.g. open Settings' fields).
  final VoidCallback? onManual;
  const PairScreen({super.key, required this.home, required this.check,
      this.scanner = _cameraScanner, this.onManual});

  @override
  State<PairScreen> createState() => _PairScreenState();
}

enum _Phase { scanning, checking, paired, failed }

class _PairScreenState extends State<PairScreen> {
  _Phase _phase = _Phase.scanning;
  String? _message;     // a bad code or camera problem while scanning; the result after
  String? _lastBad;     // don't flash the same wrong code every frame

  Future<void> _onCode(String code) async {
    if (_phase != _Phase.scanning) return;
    final r = parsePairPayload(code);
    if (!r.ok) {
      if (code != _lastBad) setState(() { _lastBad = code; _message = r.error; });
      return;
    }
    setState(() { _phase = _Phase.checking; _message = null; });
    await widget.home.save(r.server!);
    final result = await widget.check();
    if (!mounted) return;
    if (result == HomeWebClient.connected) {
      setState(() { _phase = _Phase.paired; _message = 'Paired with your desktop.'; });
    } else {
      // The code came from the user's own desktop, so keep it: most failures
      // are the network (phone not on the tailnet yet), fixable without a rescan.
      setState(() {
        _phase = _Phase.failed;
        _message = '$result\nThe address and token are saved; use Test in Settings once connected.';
      });
    }
  }

  void _onError(String message) {
    if (mounted) setState(() => _message = message);
  }

  void _retry() => setState(() { _phase = _Phase.scanning; _message = null; _lastBad = null; });

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final scanning = _phase == _Phase.scanning;
    return Scaffold(
      appBar: AppBar(title: const Text('Pair with desktop')),
      body: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Text('On your desktop, open IO → Settings → Pair phone and show the QR. '
              'Both devices need to be on the same Tailscale tailnet (or the same Wi-Fi).',
              style: t.bodyMedium),
          const SizedBox(height: 16),
          Expanded(
            child: ClipRRect(
              borderRadius: BorderRadius.circular(16),
              child: ColoredBox(
                color: Colors.black,
                child: scanning
                    ? widget.scanner(context, _onCode, _onError)
                    : Center(child: _phase == _Phase.checking
                        ? const CircularProgressIndicator(key: Key('pair-checking'))
                        : Icon(_phase == _Phase.paired ? Icons.check_circle : Icons.error_outline,
                            size: 72, color: _phase == _Phase.paired ? Colors.greenAccent : Colors.orangeAccent)),
              ),
            ),
          ),
          const SizedBox(height: 16),
          if (_message != null)
            Text(_message!, key: const Key('pair-message'), style: t.bodyLarge, textAlign: TextAlign.center),
          if (_phase == _Phase.checking)
            Text('Checking the connection…', style: t.bodyLarge, textAlign: TextAlign.center),
          const SizedBox(height: 12),
          if (_phase == _Phase.paired)
            FilledButton(key: const Key('pair-done'), onPressed: () => Navigator.of(context).pop(true),
                child: const Text('Done')),
          if (_phase == _Phase.failed)
            FilledButton(key: const Key('pair-retry'), onPressed: _retry, child: const Text('Scan again')),
          if (widget.onManual != null && _phase != _Phase.paired)
            TextButton(key: const Key('pair-manual'), onPressed: widget.onManual,
                child: const Text('Enter address and token instead')),
        ]),
      ),
    );
  }
}
