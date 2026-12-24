/// The Stop button for a phone turn. The phone runs the turn itself and only
/// its model calls travel to the desktop (POST /phone/complete), so Stop does
/// two things: ends the local wait and tells the desktop (POST /stop) to drop
/// the model call. Nothing here is a model call; the "Stopped" line is a
/// template, like the desktop's (io_assistant/cancel.py stopped_text).
library;

import 'dart:async';
import 'dart:io';
import 'package:http/http.dart' as http;
import 'home_server.dart';

/// One turn's stop flag, plus what the turn had already done when it stopped.
class TurnStop {
  bool stopped = false;
  final notes = <String>[];
  final _c = Completer<void>();
  Future<void> get whenStopped => _c.future;

  void stop() {
    if (stopped) return;
    stopped = true;
    _c.complete();
  }

  /// Called by the orchestrator at safe points; never starts a write once stopped.
  void check() {
    if (stopped) throw TurnStopped();
  }
}

class TurnStopped implements Exception {}

String stoppedText(List<String> notes) => notes.isEmpty
    ? 'Stopped. Nothing was changed.'
    : 'Stopped.\n\n${notes.map((n) => '- $n').join('\n')}\n\nNothing else was done.';

const desktopUnreachableOnStop =
    "I couldn't reach your desktop to stop it, so its model may still be finishing the last call. "
    'Nothing more will happen on this phone.';

/// Tells the paired desktop to stop. True when it answered; false when it
/// can't be reached (or rejected the token): the caller says so.
typedef DesktopStop = Future<bool> Function();

class HomeStop {
  final http.Client _http;
  final Future<HomeServer?> Function() home;
  final Duration timeout;
  HomeStop(this._http, this.home, {this.timeout = const Duration(seconds: 5)});

  Future<bool> call() async {
    final h = await home();
    if (h == null || h.baseUrl.isEmpty) return false;
    try {
      final r = await _http
          .post(Uri.parse('${h.baseUrl}/stop'), headers: {'authorization': 'Bearer ${h.token}'})
          .timeout(timeout);
      return r.statusCode == 200;
    } on http.ClientException {
      return false;
    } on SocketException {
      return false;
    } on TimeoutException {
      return false;
    }
  }
}
