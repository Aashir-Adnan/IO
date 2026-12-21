/// `io-pair:` links the phone is opened with: the desktop's /phone page has a
/// "Pair now" button that links to the same `io-pair:v1?url=…&token=…` payload
/// the QR scanner reads. Android hands the link to MainActivity (intent filter
/// in AndroidManifest.xml), which passes it here over a MethodChannel.
/// Nothing is fetched; the link is only parsed (pairing.dart).
library;

import 'dart:async';

import 'package:flutter/services.dart';

import 'pairing.dart';

/// True for a string worth offering to the pairing screen.
bool isPairLink(String? s) =>
    s != null && s.trim().toLowerCase().startsWith('$pairScheme:');

abstract class PairLinks {
  /// The link the app was launched with, if any (read once).
  Future<String?> initial();

  /// Links that arrive while the app is already running.
  Stream<String> get stream;
}

class ChannelPairLinks implements PairLinks {
  static const _channel = MethodChannel('io/pair_link');
  final _ctrl = StreamController<String>.broadcast();

  ChannelPairLinks() {
    _channel.setMethodCallHandler((call) async {
      final v = call.arguments;
      if (call.method == 'link' && v is String && isPairLink(v)) _ctrl.add(v);
    });
  }

  @override
  Future<String?> initial() async {
    try {
      final v = await _channel.invokeMethod<String>('initialLink');
      return isPairLink(v) ? v : null;
    } on MissingPluginException {
      return null; // not Android (desktop/test host)
    } on PlatformException {
      return null;
    }
  }

  @override
  Stream<String> get stream => _ctrl.stream;
}
