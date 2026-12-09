import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Key/value storage for secrets (tokens, vault keys).
abstract class TokenStore {
  Future<String?> read(String key);
  Future<void> write(String key, String value);
  Future<void> delete(String key);

  /// Every key in the store (used to wipe a member's data on sign-out, see auth/device_wipe.dart).
  Future<Set<String>> keys();
}

/// In-memory store for tests and dev mode.
class MemoryTokenStore implements TokenStore {
  final Map<String, String> values = {};

  @override
  Future<String?> read(String key) async => values[key];

  @override
  Future<void> write(String key, String value) async => values[key] = value;

  @override
  Future<void> delete(String key) async => values.remove(key);

  @override
  Future<Set<String>> keys() async => values.keys.toSet();
}

/// flutter_secure_storage: iOS Keychain (this device only, after first unlock),
/// Android Keystore-backed encrypted storage.
class SecureTokenStore implements TokenStore {
  SecureTokenStore([FlutterSecureStorage? storage])
    : _s = storage ?? const FlutterSecureStorage(
        iOptions: IOSOptions(accessibility: KeychainAccessibility.first_unlock_this_device));

  final FlutterSecureStorage _s;

  @override
  Future<String?> read(String key) => _s.read(key: key);

  @override
  Future<void> write(String key, String value) => _s.write(key: key, value: value);

  @override
  Future<void> delete(String key) => _s.delete(key: key);

  @override
  Future<Set<String>> keys() async => (await _s.readAll()).keys.toSet();
}
