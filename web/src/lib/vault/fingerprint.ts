/**
 * Vault key fingerprints and safety numbers (services/agora/modules/vault/keys.py, byte-exact).
 * Always computed here, from the public key this browser actually wraps to, so a server that swapped a key
 * cannot also show a matching fingerprint.
 *   fingerprint   = hex SHA-256("agora-vault/v1|fingerprint" || raw 32-byte public key)
 *   safety number = SHA-512("agora-vault/v1|safety|" + fpLow + "|" + fpHigh) (the two fingerprints sorted);
 *                   12 groups: big-endian uint of bytes [5i, 5i+5) mod 100000, 5 digits each.
 */
import { sha256, sha512 } from "@noble/hashes/sha2.js";
import { b64d } from "./crypto";

const enc = new TextEncoder();
const hex = (b: Uint8Array) => Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");

export function fingerprint(publicKeyB64: string): string {
  const raw = b64d(publicKeyB64);
  const prefix = enc.encode("agora-vault/v1|fingerprint");
  const data = new Uint8Array(prefix.length + raw.length);
  data.set(prefix);
  data.set(raw, prefix.length);
  return hex(sha256(data));
}

/** "2d91 5ae6 bf49 …" for display. */
export function formatFingerprint(fp: string, groups = 16): string {
  return (fp.match(/.{1,4}/g) ?? []).slice(0, groups).join(" ");
}

export function safetyNumber(keyA: string, keyB: string): string {
  const [f1, f2] = [fingerprint(keyA), fingerprint(keyB)].sort();
  const d = sha512(enc.encode(`agora-vault/v1|safety|${f1}|${f2}`));
  const out: string[] = [];
  for (let i = 0; i < 12; i++) {
    let n = 0;
    for (let j = 0; j < 5; j++) n = n * 256 + d[i * 5 + j]!;
    out.push(String(n % 100000).padStart(5, "0"));
  }
  return out.join(" ");
}
