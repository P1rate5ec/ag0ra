import '../api/json_http.dart';
import '../auth/device_wipe.dart' show deviceOwnerKey;
import '../auth/token_store.dart';
import '../features/features_client.dart';
import 'vault_crypto.dart';
import 'vault_fingerprint.dart';

/// The account already has a different vault key (another phone, the web).
/// Replacing it needs the member's explicit confirmation of [currentFingerprint]
/// (server: 409 `key_exists`). [pending] is the new key this phone would use.
class VaultKeyExists implements Exception {
  VaultKeyExists(this.currentFingerprint, this.pending);

  final String? currentFingerprint;
  final VaultIdentity pending;

  @override
  String toString() => 'This account already has a vault key'
    '${currentFingerprint == null ? '' : ' (${formatFingerprint(currentFingerprint!, groups: 4)}…)'}.';
}

/// Replacing a key needs a sign-in within the last few minutes
/// (server: 401 `reauth_required`). Sign in again, then retry.
class VaultReauthRequired implements Exception {
  @override
  String toString() => 'For your safety, replacing your vault key needs a fresh sign-in.';
}

/// Loads or creates this device's vault identity. The private seed is kept
/// only in secure storage (Keychain / Keystore) and never sent anywhere; the
/// public key is registered with `PUT /v1/vault/keys/me` on creation.
///
/// A key is never replaced silently (audit H8): when the account already has
/// another key, [identity] throws [VaultKeyExists] and nothing is stored; the
/// screen shows the current fingerprint and only [replace] (with that
/// fingerprint, after a recent sign-in) swaps it. Same rules as the web
/// client (web/src/lib/vault/keyChange.ts).
///
/// Limits (vault README): one key per user, so a second device that creates a
/// new key makes entries wrapped to the old key unreadable there. Multi-device
/// key sync is not built.
class VaultKeys {
  VaultKeys(this.store, this.client);

  final TokenStore store;
  final FeaturesClient client;
  /// Where the seed lived before it was tied to the device owner (still used when no owner is recorded).
  static const key = 'agora.vault.x25519_seed';

  /// The seed of [owner] (an Agora user id). Kept across a normal sign-out on this phone; deleted when another
  /// member signs in here, on delete account, or on request (auth/device_wipe.dart).
  static String keyFor(String owner) => '$key.$owner';

  /// The storage key for the member who owns this phone's data (`agora.device.owner`).
  Future<String> _slot() async {
    final owner = await store.read(deviceOwnerKey);
    if (owner == null) return key;
    final scoped = keyFor(owner);
    final legacy = await store.read(key);
    if (legacy != null) {
      if (await store.read(scoped) == null) await store.write(scoped, legacy);
      await store.delete(key);
    }
    return scoped;
  }

  Future<VaultIdentity> identity() async {
    final slot = await _slot();
    final saved = await store.read(slot);
    if (saved != null) return VaultIdentity.fromSeed(unb64(saved));
    final id = await VaultIdentity.generate();
    try {
      await client.putVaultKey(id.publicKeyB64);
    } on AgoraApiException catch (e) {
      throw _translate(e, id);
    }
    await store.write(slot, b64(id.seed));
    return id;
  }

  /// Replace the account's key whose fingerprint the member confirmed
  /// ([expectedFingerprint]) with [pending]. Throws [VaultReauthRequired]
  /// when the sign-in is too old, [VaultKeyExists] when the key changed again.
  Future<VaultIdentity> replace(VaultIdentity pending, String expectedFingerprint) async {
    try {
      await client.putVaultKey(pending.publicKeyB64, expectedFingerprint: expectedFingerprint);
    } on AgoraApiException catch (e) {
      throw _translate(e, pending);
    }
    await store.write(await _slot(), b64(pending.seed));
    return pending;
  }

  /// This phone's key fingerprint, or null before a key exists here.
  Future<String?> localFingerprint() async {
    final saved = await store.read(await _slot());
    if (saved == null) return null;
    return vaultFingerprint((await VaultIdentity.fromSeed(unb64(saved))).publicKeyB64);
  }

  static Object _translate(AgoraApiException e, VaultIdentity pending) {
    if (e.statusCode == 409) {
      final fp = e.detail?['current_fingerprint'];
      return VaultKeyExists(fp is String ? fp : null, pending);
    }
    if (e.statusCode == 401 && e.code == 'reauth_required') return VaultReauthRequired();
    return e;
  }
}
