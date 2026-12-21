import 'package:flutter/material.dart';

/// Stand-in for the QR PairScreen (built separately). At merge, point
/// Routes.pair at PairScreen and delete this file.
class PairPlaceholder extends StatelessWidget {
  const PairPlaceholder({super.key});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      key: const Key('pair-screen'),
      appBar: AppBar(title: const Text('Pair with desktop')),
      body: const Padding(
        padding: EdgeInsets.all(24),
        child: Text('Pairing by QR code is on its way. For now, enter your desktop\'s '
            'address and token in Settings → Home server.'),
      ),
    );
  }
}
