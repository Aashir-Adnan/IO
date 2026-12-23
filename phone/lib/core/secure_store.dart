import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// The subset of FlutterSecureStorage's API SecureStore needs — lets tests
/// inject a fake instead of touching the real platform keystore.
abstract class KeyValueStore {
  Future<void> write({required String key, required String? value});
  Future<String?> read({required String key});
}

class PlatformKeyValueStore implements KeyValueStore {
  final FlutterSecureStorage _fs;
  PlatformKeyValueStore([FlutterSecureStorage? fs])
      : _fs = fs ?? const FlutterSecureStorage();

  @override
  Future<void> write({required String key, required String? value}) =>
      value == null ? _fs.delete(key: key) : _fs.write(key: key, value: value);

  @override
  Future<String?> read({required String key}) => _fs.read(key: key);
}

/// The OS keystore, for the app's small flags (e.g. IntroStore). The phone
/// holds no cloud-AI credential: model calls run on the paired desktop.
class SecureStore {
  /// Where versions before 2026-12-22 kept an Anthropic API key.
  static const _legacyApiKeyName = 'anthropic_api_key';
  final KeyValueStore _kv;
  SecureStore([KeyValueStore? kv]) : _kv = kv ?? PlatformKeyValueStore();

  KeyValueStore get kv => _kv;

  /// Delete a key an older version stored, so none lingers on the phone.
  Future<void> forgetLegacyApiKey() => _kv.write(key: _legacyApiKeyName, value: null);
}
