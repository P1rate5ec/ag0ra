/// Vault key fingerprints and safety numbers, byte-exact with the Python
/// reference (services/agora/modules/vault/keys.py) and the web client
/// (web/src/lib/vault/fingerprint.ts). Always computed on the phone from the
/// public key itself, so a server that swapped a key cannot also show a
/// matching fingerprint.
///   fingerprint   = hex SHA-256("agora-vault/v1|fingerprint" || raw 32-byte public key)
///   safety number = SHA-512("agora-vault/v1|safety|" + fpLow + "|" + fpHigh)
///                   (the two fingerprints sorted); 12 groups: big-endian uint
///                   of bytes [5i, 5i+5) mod 100000, 5 digits each.
library;

import 'dart:convert';

import 'package:crypto/crypto.dart';

final _fpPrefix = utf8.encode('agora-vault/v1|fingerprint');

String vaultFingerprint(String publicKeyB64) =>
  sha256.convert([..._fpPrefix, ...base64.decode(publicKeyB64)]).toString();

/// "2d91 5ae6 bf49 …" for display ([groups] groups of 4 hex digits).
String formatFingerprint(String fp, {int groups = 16}) {
  final out = <String>[];
  for (var i = 0; i < fp.length && out.length < groups; i += 4) {
    out.add(fp.substring(i, i + 4 > fp.length ? fp.length : i + 4));
  }
  return out.join(' ');
}

String vaultSafetyNumber(String keyA, String keyB) {
  final fps = [vaultFingerprint(keyA), vaultFingerprint(keyB)]..sort();
  final d = sha512.convert(utf8.encode('agora-vault/v1|safety|${fps[0]}|${fps[1]}')).bytes;
  final out = <String>[];
  for (var i = 0; i < 12; i++) {
    var n = 0;
    for (var j = 0; j < 5; j++) {
      n = n * 256 + d[i * 5 + j];
    }
    out.add((n % 100000).toString().padLeft(5, '0'));
  }
  return out.join(' ');
}
