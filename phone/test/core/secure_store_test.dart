import 'package:flutter_test/flutter_test.dart';
import 'package:io_phone/core/secure_store.dart';

class FakeKv implements KeyValueStore {
  final Map<String, String> data = {};
  @override
  Future<void> write({required String key, required String? value}) async {
    if (value == null) { data.remove(key); } else { data[key] = value; }
  }
  @override
  Future<String?> read({required String key}) async => data[key];
}

void main() {
  test('an Anthropic key left by an older version is deleted', () async {
    final kv = FakeKv()..data['anthropic_api_key'] = 'sk-ant-xyz';
    await SecureStore(kv).forgetLegacyApiKey();
    expect(kv.data.containsKey('anthropic_api_key'), isFalse);
  });

  test('forgetting touches nothing else', () async {
    final kv = FakeKv()..data['home_server_url'] = 'http://x';
    await SecureStore(kv).forgetLegacyApiKey();
    expect(kv.data, {'home_server_url': 'http://x'});
  });
}
