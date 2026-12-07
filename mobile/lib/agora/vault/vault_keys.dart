import '../auth/token_store.dart';
import '../features/features_client.dart';
import 'vault_crypto.dart';

/// Loads or creates this device's vault identity. The private seed is kept
/// only in secure storage (Keychain / Keystore) and never sent anywhere; the
/// public key is registered with `PUT /v1/vault/keys/me` on creation.
///
/// Limits (vault README): one key per user, so a second device that creates a
/// new key makes entries wrapped to the old key unreadable there. Multi-device
/// key sync is not built.
class VaultKeys {
  VaultKeys(this.store, this.client);

  final TokenStore store;
  final FeaturesClient client;
  static const key = 'agora.vault.x25519_seed';

  Future<VaultIdentity> identity() async {
    final saved = await store.read(key);
    if (saved != null) return VaultIdentity.fromSeed(unb64(saved));
    final id = await VaultIdentity.generate();
    await client.putVaultKey(id.publicKeyB64);
    await store.write(key, b64(id.seed));
    return id;
  }
}
