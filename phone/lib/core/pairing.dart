/// Pairing with the desktop by QR code. The desktop (Settings → Pair phone)
/// shows `io-pair:v1?url=<url>&token=<token>`; this parses and validates it and
/// decodes QR codes from camera frames. All deterministic and on-device: the
/// decoder is zxing2 (pure Dart), so no frame or code ever leaves the phone.
library;

import 'dart:typed_data';

import 'package:zxing2/qrcode.dart';

import 'home_server.dart';

const pairScheme = 'io-pair';
const pairVersion = 'v1';

/// The outcome of reading a scanned string: a [server] or an [error] a person
/// can act on.
class PairParse {
  final HomeServer? server;
  final String? error;
  const PairParse.ok(HomeServer this.server) : error = null;
  const PairParse.fail(String this.error) : server = null;
  bool get ok => server != null;
}

final _tokenChars = RegExp(r'^[A-Za-z0-9_\-]+$');

PairParse parsePairPayload(String raw) {
  final s = raw.trim();
  if (!s.toLowerCase().startsWith('$pairScheme:')) {
    return const PairParse.fail("That's not an IO pairing code. On your desktop open "
        'Settings → Pair phone and scan the code shown there.');
  }
  final rest = s.substring(pairScheme.length + 1);
  final q = rest.indexOf('?');
  final version = q < 0 ? rest : rest.substring(0, q);
  if (version != pairVersion) {
    return const PairParse.fail('This code is from a newer IO desktop. Update the phone app, then scan again.');
  }
  final Map<String, String> params;
  try {
    params = Uri.splitQueryString(q < 0 ? '' : rest.substring(q + 1));
  } on FormatException {
    return const PairParse.fail("That pairing code is damaged. Show a fresh one on your desktop and try again.");
  }
  final url = (params['url'] ?? '').trim();
  final token = (params['token'] ?? '').trim();
  final u = Uri.tryParse(url);
  if (u == null || !(u.scheme == 'http' || u.scheme == 'https') || u.host.isEmpty
      || u.userInfo.isNotEmpty || u.hasQuery || u.hasFragment
      || (u.path.isNotEmpty && u.path != '/')) {
    return const PairParse.fail("That pairing code has no usable desktop address. Show a fresh one and try again.");
  }
  if (token.length < 16 || token.length > 256 || !_tokenChars.hasMatch(token)) {
    return const PairParse.fail("That pairing code has no valid token. Show a fresh one and try again.");
  }
  return PairParse.ok(HomeServer(HomeServerStore.normalizeUrl(url), token));
}

/// A camera Y plane as zxing input: [stride] bytes per row, [width] used.
class _YPlane extends LuminanceSource {
  final Int8List _y;
  final int _stride;
  _YPlane(Uint8List y, super.width, super.height, this._stride)
      : _y = Int8List.view(y.buffer, y.offsetInBytes, y.lengthInBytes);

  @override
  Int8List getRow(int y, Int8List? row) {
    final r = (row == null || row.length < width) ? Int8List(width) : row;
    r.setRange(0, width, _y, y * _stride);
    return r;
  }

  @override
  Int8List getMatrix() {
    if (_stride == width && _y.length == width * height) return _y;
    final m = Int8List(width * height);
    for (var r = 0; r < height; r++) {
      m.setRange(r * width, r * width + width, _y, r * _stride);
    }
    return m;
  }
}

/// Decode a QR code from an 8-bit luminance plane (the camera's Y plane:
/// [rowStride] bytes per row, [width] of them used). Null when there's none.
String? decodeQrLuminance(Uint8List y, int width, int height, {int? rowStride}) {
  final stride = rowStride ?? width;
  if (width <= 0 || height <= 0 || y.length < stride * (height - 1) + width) return null;
  try {
    return QRCodeReader().decode(BinaryBitmap(HybridBinarizer(_YPlane(y, width, height, stride)))).text;
  } on ReaderException {
    return null;
  } catch (_) {
    return null; // a torn or odd frame: just try the next one
  }
}
