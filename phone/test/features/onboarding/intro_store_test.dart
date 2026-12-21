import 'package:flutter_test/flutter_test.dart';
import 'package:io_phone/core/secure_store.dart';
import 'package:io_phone/features/onboarding/intro_store.dart';

class _FakeKv implements KeyValueStore {
  final Map<String, String> data = {};
  @override
  Future<void> write({required String key, required String? value}) async {
    if (value == null) { data.remove(key); } else { data[key] = value; }
  }
  @override
  Future<String?> read({required String key}) async => data[key];
}

void main() {
  test('a fresh install has not seen the intro', () async {
    expect(await IntroStore(_FakeKv()).seen(), isFalse);
  });

  test('marking it seen sticks', () async {
    final kv = _FakeKv();
    await IntroStore(kv).markSeen();
    expect(await IntroStore(kv).seen(), isTrue);
  });

  test('it shares the keystore with the API key without touching it', () async {
    final kv = _FakeKv();
    final secure = SecureStore(kv);
    await secure.setApiKey('sk-ant-x');
    await IntroStore(secure.kv).markSeen();
    expect(await secure.getApiKey(), 'sk-ant-x');
  });
}
