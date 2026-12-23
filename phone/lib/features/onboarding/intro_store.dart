import '../../core/secure_store.dart';

/// Whether the first-run intro has been seen. Kept in the same keystore as
/// the app's other flags (no extra dependency); Settings → Replay intro shows it again.
class IntroStore {
  static const _name = 'intro_seen';
  final KeyValueStore _kv;
  IntroStore(this._kv);

  Future<bool> seen() async => (await _kv.read(key: _name)) == '1';
  Future<void> markSeen() => _kv.write(key: _name, value: '1');
}
