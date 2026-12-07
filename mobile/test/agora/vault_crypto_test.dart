import 'dart:convert';
import 'dart:io';

import 'package:checks/checks.dart';
import 'package:test/test.dart';
import 'package:zulip/agora/vault/vault_crypto.dart';

/// Fixtures from the Python reference: test/agora/fixtures/gen_vault_fixtures.py.
Map<String, Object?> fixture() => (jsonDecode(
  File('test/agora/fixtures/vault_v1.json').readAsStringSync()) as Map).cast<String, Object?>();

void main() {
  final f = fixture();
  final det = (f['deterministic'] as Map).cast<String, Object?>();
  final random = (f['random_body'] as Map).cast<String, Object?>();

  test('same public key from the same private seed as Python', () async {
    final me = await VaultIdentity.fromSeed(unb64(f['owner_private_key'] as String));
    check(me.publicKeyB64).equals(f['owner_public_key'] as String);
  });

  test('unwraps and decrypts an entry produced by the Python client', () async {
    final me = await VaultIdentity.fromSeed(unb64(f['owner_private_key'] as String));
    final k = await unwrapKey((random['owner_wrapped_key'] as Map).cast(), me);
    check(b64(k)).equals(f['entry_key'] as String);
    final clear = await decryptEntry(random['ciphertext'] as String, random['nonce'] as String, k);
    check(utf8.decode(clear)).equals(f['plaintext_utf8'] as String);
    check(await sha256Hex(clear)).equals(f['sha256'] as String);
  });

  test('wrap and content encryption are byte-identical to Python for fixed randomness', () async {
    final k = unb64(f['entry_key'] as String);
    final env = await wrapKey(k, f['owner_public_key'] as String,
      ephemeralSeed: unb64(det['ephemeral_private_key'] as String),
      nonce: unb64(det['wrap_nonce'] as String));
    check(env).deepEquals((det['envelope'] as Map).cast<String, Object?>());
    final enc = await encryptEntry(utf8.encode(f['plaintext_utf8'] as String),
      f['owner_public_key'] as String, entryKey: k, nonce: unb64(det['content_nonce'] as String));
    check(enc.body['ciphertext']).equals(det['ciphertext']);
    check(enc.body['sha256']).equals(f['sha256']);
  });

  test('round trip with a fresh identity, share to another user, encrypted title', () async {
    final alice = await VaultIdentity.generate();
    final bob = await VaultIdentity.generate();
    final enc = await encryptEntry(utf8.encode('secret idea'), alice.publicKeyB64, title: 'Working title');
    final k = await unwrapKey((enc.body['owner_wrapped_key'] as Map).cast(), alice);
    check((await decryptMeta(enc.body['encrypted_meta'], k))!).deepEquals({'title': 'Working title'});
    final toBob = await wrapKey(k, bob.publicKeyB64);
    final kb = await unwrapKey(toBob, bob);
    check(utf8.decode(await decryptEntry(enc.body['ciphertext'] as String, enc.body['nonce'] as String, kb)))
      .equals('secret idea');
    // Alice cannot open Bob's envelope (AAD binds the recipient key).
    await check(unwrapKey(toBob, alice)).throws<Object>();
  });

  test('tampered ciphertext fails', () async {
    final me = await VaultIdentity.fromSeed(unb64(f['owner_private_key'] as String));
    final k = await unwrapKey((random['owner_wrapped_key'] as Map).cast(), me);
    final ct = unb64(random['ciphertext'] as String)..[0] ^= 1;
    await check(decryptEntry(b64(ct), random['nonce'] as String, k)).throws<Object>();
  });
}
