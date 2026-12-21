import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:io_phone/core/pairing.dart';
import 'package:zxing2/qrcode.dart';

const tok = 'Zq3_fixture-token-not-a-secret-0123456789abcd';

String payload(String url, String token) =>
    'io-pair:v1?url=${Uri.encodeComponent(url)}&token=${Uri.encodeComponent(token)}';

/// Render [text] as a QR luminance plane (dark = 0, light = 255), [scale] px a module.
(Uint8List, int) render(String text, {int scale = 4, int border = 4}) {
  final m = Encoder.encode(text, ErrorCorrectionLevel.m).matrix!;
  final n = m.width + 2 * border;
  final side = n * scale;
  final px = Uint8List(side * side)..fillRange(0, side * side, 255);
  for (var y = 0; y < side; y++) {
    for (var x = 0; x < side; x++) {
      final r = y ~/ scale - border, c = x ~/ scale - border;
      if (r >= 0 && c >= 0 && r < m.height && c < m.width && m.get(c, r) == 1) px[y * side + x] = 0;
    }
  }
  return (px, side);
}

void main() {
  group('parsePairPayload', () {
    test('a desktop code gives address and token', () {
      final r = parsePairPayload(payload('http://100.101.102.103:8765', tok));
      expect(r.ok, isTrue);
      expect(r.server!.baseUrl, 'http://100.101.102.103:8765');
      expect(r.server!.token, tok);
    });

    test('surrounding whitespace and a trailing slash are tolerated', () {
      final r = parsePairPayload('  ${payload('http://192.168.1.20:8765/', tok)}\n');
      expect(r.server!.baseUrl, 'http://192.168.1.20:8765');
    });

    test('anything else is not an IO code', () {
      for (final s in ['', 'https://example.com', 'WIFI:S:home;T:WPA;P:pw;;', 'io-pair']) {
        final r = parsePairPayload(s);
        expect(r.ok, isFalse, reason: s);
        expect(r.error, contains('not an IO pairing code'), reason: s);
      }
    });

    test('a newer version asks for an app update', () {
      final r = parsePairPayload(payload('http://1.2.3.4:8765', tok).replaceFirst('v1', 'v2'));
      expect(r.error, contains('newer IO desktop'));
    });

    test('bad addresses are refused', () {
      for (final u in ['', 'ftp://1.2.3.4', 'http://', 'http://u:p@1.2.3.4:8765',
          'http://1.2.3.4:8765/web?q=x', 'http://1.2.3.4:8765/some/path', '1.2.3.4:8765']) {
        expect(parsePairPayload(payload(u, tok)).error, contains('no usable desktop address'), reason: u);
      }
    });

    test('bad tokens are refused', () {
      for (final t in ['', 'short', 'has space in it xxxxxxxx', 'x' * 300, 'quote"token-0123456789']) {
        expect(parsePairPayload(payload('http://1.2.3.4:8765', t)).error,
            contains('no valid token'), reason: t);
      }
    });

    test('a missing token is refused', () {
      expect(parsePairPayload('io-pair:v1?url=${Uri.encodeComponent('http://1.2.3.4:8765')}').ok, isFalse);
    });
  });

  group('decodeQrLuminance', () {
    test('reads a code from a luminance plane', () {
      final p = payload('http://100.64.0.2:8765', tok);
      final (px, side) = render(p);
      expect(decodeQrLuminance(px, side, side), p);
    });

    test('honours a row stride wider than the image (camera padding)', () {
      final p = payload('http://100.64.0.2:8765', tok);
      final (px, side) = render(p);
      const pad = 24;
      final padded = Uint8List((side + pad) * side)..fillRange(0, (side + pad) * side, 255);
      for (var y = 0; y < side; y++) {
        padded.setRange(y * (side + pad), y * (side + pad) + side, px, y * side);
      }
      expect(decodeQrLuminance(padded, side, side, rowStride: side + pad), p);
    });

    test('no code -> null, not a throw', () {
      expect(decodeQrLuminance(Uint8List(64 * 64)..fillRange(0, 64 * 64, 200), 64, 64), isNull);
    });

    test("the desktop's own QR decodes and parses (fixture from tool/make_pair_fixture.py)", () {
      final pgm = File('test/fixtures/pair/desktop_qr.pgm').readAsBytesSync();
      final want = File('test/fixtures/pair/desktop_qr.txt').readAsStringSync().trim();
      // "P5 <w> <h> 255\n" then raw bytes
      final nl = pgm.indexOf(10);
      final head = String.fromCharCodes(pgm.sublist(0, nl)).split(' ');
      final w = int.parse(head[1]), h = int.parse(head[2]);
      final code = decodeQrLuminance(Uint8List.fromList(pgm.sublist(nl + 1)), w, h);
      expect(code, want);
      final r = parsePairPayload(code!);
      expect(r.server!.baseUrl, 'http://100.101.102.103:8765');
      expect(r.server!.token, tok);
    });
  });
}
