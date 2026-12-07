/**
 * Safety numbers for the OpenPGP mode, built the same way as the `agora-e2e/v1` number (README "Safety number"), but
 * over each device's OpenPGP fingerprint: per user `h = "agora-openpgp|fp|" + user_id`, then for each fingerprint
 * (raw bytes, sorted bytewise) `h = SHA512(h || fp)`, and `fp = SHA512(h)[:30]`. The two per-user values are sorted,
 * cut into six 5-byte chunks each, and each chunk is printed as `int % 100000` in 5 digits: 60 digits in all.
 * Both sides compute the same number. It changes when either person adds or removes a device.
 */
import { sha512 } from "@noble/hashes/sha2.js";

const enc = new TextEncoder();

function hexBytes(hex: string): Uint8Array {
  const clean = hex.replace(/[^0-9a-f]/gi, "");
  const out = new Uint8Array(clean.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(clean.slice(i * 2, i * 2 + 2), 16);
  return out;
}

function cmp(a: Uint8Array, b: Uint8Array): number {
  for (let i = 0; i < Math.min(a.length, b.length); i++) if (a[i] !== b[i]) return (a[i] ?? 0) - (b[i] ?? 0);
  return a.length - b.length;
}

function cat(a: Uint8Array, b: Uint8Array): Uint8Array {
  const out = new Uint8Array(a.length + b.length);
  out.set(a);
  out.set(b, a.length);
  return out;
}

function userPrint(userId: string, fingerprints: string[]): Uint8Array {
  const keys = fingerprints.map(hexBytes).sort(cmp);
  let h: Uint8Array = enc.encode(`agora-openpgp|fp|${userId}`);
  for (const k of keys) h = sha512(cat(h, k));
  return sha512(h).slice(0, 30);
}

export function digits(fps: Uint8Array[]): string {
  const out: string[] = [];
  for (const fp of [...fps].sort(cmp)) {
    for (let i = 0; i < 30; i += 5) {
      let n = 0n;
      for (const x of fp.subarray(i, i + 5)) n = (n << 8n) | BigInt(x);
      out.push((n % 100000n).toString().padStart(5, "0"));
    }
  }
  return out.join(" ");
}

export function pgpSafetyNumber(userA: string, fingerprintsA: string[], userB: string, fingerprintsB: string[]): string {
  return digits([userPrint(userA, fingerprintsA), userPrint(userB, fingerprintsB)]);
}

/** "ABCD 1234 ..." groups of four for reading a fingerprint aloud. */
export function groupFingerprint(fp: string): string {
  return fp.toUpperCase().replace(/[^0-9A-F]/g, "").replace(/(.{4})/g, "$1 ").trim();
}
