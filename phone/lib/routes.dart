/// Named routes, registered in IoApp.routes.
class Routes {
  /// QR pairing with the desktop. The pairing session (io-qr-pairing) owns
  /// the real PairScreen; until it is merged this route shows
  /// features/onboarding/pair_placeholder.dart.
  static const pair = '/pair';
}
