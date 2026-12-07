/**
 * Vault key recovery, protocol `agora-vault-recovery/v1` (services/agora/modules/vault/README.md "Key recovery",
 * byte-exact with recovery_protocol.py). Everything here runs in the browser: the recovery key, the shares and the
 * identity private key never go to Agora. Needs an external security review before real use (docs/NEEDS_HUMAN.md).
 */
import { getCryptoKey, getSecretJson, putCryptoKey, putSecretJson, deleteCryptoKey, deleteSecret } from "@/lib/keystore/keystore";
import { b64d, b64e, importIdentityRaw, randomBytes, unwrapKey, wrapKey, type Envelope, type Identity, type WrappedIdentity } from "@/lib/vault/crypto";
import { combine, split } from "./shamir";

type Bytes = Uint8Array<ArrayBuffer>;
const enc = new TextEncoder();
const dec = new TextDecoder();
const V = "agora-vault-recovery/v1";
const CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";
const KEY_CHARS = 52;
const GROUP = 4;

const subtle = (): SubtleCrypto => {
  if (!globalThis.crypto?.subtle) throw new Error("WebCrypto is not available in this browser");
  return globalThis.crypto.subtle;
};
const cat = (...parts: Uint8Array[]): Bytes => {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let o = 0;
  for (const p of parts) { out.set(p, o); o += p.length; }
  return out;
};

/* ---------- recovery key ---------- */

export function generateRecoveryKey(): Bytes {
  return randomBytes(32);
}

function b32(data: Uint8Array, nchars: number): string {
  let bits = 0n;
  for (const x of data) bits = (bits << 8n) | BigInt(x);
  bits <<= BigInt(nchars * 5 - data.length * 8);
  let s = "";
  for (let i = 0; i < nchars; i++) s += CROCKFORD[Number((bits >> BigInt(5 * (nchars - 1 - i))) & 31n)];
  return s;
}
async function checksumGroup(key: Uint8Array): Promise<string> {
  const d = new Uint8Array(await subtle().digest("SHA-256", cat(enc.encode(`${V}|checksum`), key)));
  return b32(d.subarray(0, 3), 5).slice(0, GROUP);
}

/** 14 groups of 4 Crockford base32 characters; the last group is a checksum that catches typos. */
export async function formatRecoveryKey(key: Uint8Array): Promise<string> {
  if (key.length !== 32) throw new Error("Recovery key must be 32 bytes");
  const s = b32(key, KEY_CHARS) + (await checksumGroup(key));
  return s.match(/.{4}/g)!.join("-");
}

export async function parseRecoveryKey(text: string): Promise<Bytes> {
  const s = text.replace(/[\s-]/g, "").toUpperCase().replace(/[IL]/g, "1").replace(/O/g, "0");
  const bad = new Error("That does not look like a recovery key");
  if (s.length !== KEY_CHARS + GROUP || [...s].some((c) => !CROCKFORD.includes(c))) throw bad;
  let bits = 0n;
  for (const c of s.slice(0, KEY_CHARS)) bits = (bits << 5n) | BigInt(CROCKFORD.indexOf(c));
  if (bits & 0xfn) throw bad;
  bits >>= 4n;
  const key = new Uint8Array(32);
  for (let i = 31; i >= 0; i--) { key[i] = Number(bits & 0xffn); bits >>= 8n; }
  if ((await checksumGroup(key)) !== s.slice(KEY_CHARS)) throw new Error("Recovery key has a typo (checksum does not match)");
  return key;
}

/** The groups of a formatted key, for "type back group N" confirmation. */
export const keyGroups = (formatted: string): string[] => formatted.split("-");

/* ---------- backup ---------- */

export interface BackupBody { version: 1; ciphertext: string; nonce: string; key_check: string }
export interface RecoveryBundle {
  v: 1;
  created: string;
  vault: { private_key: string; public_key: string };
  securemsg?: unknown;
}

async function hkdfBits(key: Uint8Array, label: string): Promise<Bytes> {
  const ikm = await subtle().importKey("raw", key as Bytes, "HKDF", false, ["deriveBits"]);
  return new Uint8Array(await subtle().deriveBits({ name: "HKDF", hash: "SHA-256", salt: enc.encode(V), info: enc.encode(`${V}|${label}`) }, ikm, 256));
}
async function backupKey(key: Uint8Array): Promise<CryptoKey> {
  return subtle().importKey("raw", await hkdfBits(key, "backup"), { name: "AES-GCM" }, false, ["encrypt", "decrypt"]);
}
const backupAad = (userId: string) => enc.encode(`${V}|backup|${userId}`);

export async function keyCheck(key: Uint8Array): Promise<string> {
  const hk = await subtle().importKey("raw", await hkdfBits(key, "check"), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return b64e(new Uint8Array(await subtle().sign("HMAC", hk, enc.encode(`${V}|key-check`))));
}

export async function encryptBackup(key: Uint8Array, userId: string, bundle: RecoveryBundle): Promise<BackupBody> {
  const nonce = randomBytes(12);
  const ct = await subtle().encrypt({ name: "AES-GCM", iv: nonce, additionalData: backupAad(userId) }, await backupKey(key), enc.encode(JSON.stringify(bundle)));
  return { version: 1, ciphertext: b64e(new Uint8Array(ct)), nonce: b64e(nonce), key_check: await keyCheck(key) };
}

export async function decryptBackup(key: Uint8Array, userId: string, body: Pick<BackupBody, "ciphertext" | "nonce" | "key_check">): Promise<RecoveryBundle> {
  if ((await keyCheck(key)) !== body.key_check) throw new Error("That recovery key does not match your backup");
  try {
    const pt = await subtle().decrypt({ name: "AES-GCM", iv: b64d(body.nonce), additionalData: backupAad(userId) }, await backupKey(key), b64d(body.ciphertext));
    return JSON.parse(dec.decode(pt)) as RecoveryBundle;
  } catch {
    throw new Error("The backup could not be decrypted (damaged or not yours)");
  }
}

/** Read the raw identity key out of the passphrase-wrapped copy (the unlocked key is non-extractable on purpose). */
export async function revealIdentity(w: WrappedIdentity, passphrase: string): Promise<RecoveryBundle["vault"]> {
  const base = await subtle().importKey("raw", enc.encode(passphrase), "PBKDF2", false, ["deriveKey"]);
  const k = await subtle().deriveKey({ name: "PBKDF2", hash: "SHA-256", salt: b64d(w.salt), iterations: w.iterations }, base, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
  let jwk: JsonWebKey;
  try {
    jwk = JSON.parse(dec.decode(await subtle().decrypt({ name: "AES-GCM", iv: b64d(w.nonce), additionalData: enc.encode("agora-vault/v1|identity") }, k, b64d(w.ct)))) as JsonWebKey;
  } catch {
    throw new Error("Wrong passphrase");
  }
  const fromUrl = (s: string) => b64d(s.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (s.length % 4)) % 4));
  return { private_key: b64e(fromUrl(jwk.d!)), public_key: w.public_key };
}

/** An extractable identity from a decrypted bundle, ready for exportIdentity with a new passphrase. */
export async function identityFromBundle(bundle: RecoveryBundle): Promise<Identity> {
  return importIdentityRaw(bundle.vault.private_key, bundle.vault.public_key);
}

/* ---------- trusted contacts ---------- */

export interface SharePayload { v: 1; owner_id: string; x: number; t: number; y: string; key_check: string }

export async function makeShareEnvelopes(key: Uint8Array, ownerId: string, t: number, contacts: { id: string; publicKeyB64: string }[]): Promise<{ contact_id: string; envelope: Envelope }[]> {
  const check = await keyCheck(key);
  const shares = split(key, contacts.length, t);
  return Promise.all(contacts.map(async (c, i) => {
    const s = shares[i]!;
    const payload: SharePayload = { v: 1, owner_id: ownerId, x: s[0]!, t, y: b64e(s.subarray(1)), key_check: check };
    return { contact_id: c.id, envelope: await wrapKey(enc.encode(JSON.stringify(payload)), c.publicKeyB64) };
  }));
}

export function readSharePayload(raw: Uint8Array): { share: Bytes; payload: SharePayload } {
  const payload = JSON.parse(dec.decode(raw)) as SharePayload;
  return { share: cat(new Uint8Array([payload.x]), b64d(payload.y)), payload };
}

/** Contact side: open my share and re-wrap it to the requester's temporary key, after checking whose share it is. */
export async function rewrapShare(myEnvelope: Envelope, me: Identity, tempPublicKeyB64: string, expectedOwnerId: string): Promise<Envelope> {
  const raw = await unwrapKey(myEnvelope, me);
  if (readSharePayload(raw).payload.owner_id !== expectedOwnerId) throw new Error("This share belongs to someone else; do not approve");
  return wrapKey(raw, tempPublicKeyB64);
}

/** Requester side: open released shares with the temporary key and rebuild the recovery key. */
export async function combineShares(envelopes: Envelope[], temp: Identity, ownerId: string): Promise<Bytes> {
  const opened = await Promise.all(envelopes.map(async (e) => readSharePayload(await unwrapKey(e, temp))));
  const mine = opened.filter((o) => o.payload.owner_id === ownerId);
  if (mine.length < 2 || mine.length < (mine[0]?.payload.t ?? 2)) throw new Error("Not enough shares yet");
  return combine(mine.map((o) => o.share));
}

/** 8 digits both people compare by call or in person, so a swapped temporary key would be noticed. */
export async function safetyCode(tempPublicKeyB64: string): Promise<string> {
  const d = new Uint8Array(await subtle().digest("SHA-256", cat(enc.encode(`${V}|verify`), b64d(tempPublicKeyB64))));
  const n = (((d[0]! << 24) >>> 0) + (d[1]! << 16) + (d[2]! << 8) + d[3]!) % 100_000_000;
  return `${String(Math.floor(n / 10_000)).padStart(4, "0")} ${String(n % 10_000).padStart(4, "0")}`;
}

/* ---------- temporary key for a recovery request (kept on this device, non-extractable) ---------- */

const tempName = (userId: string) => `vault/recovery-temp/${userId}`;

export async function newTempIdentity(userId: string): Promise<Identity> {
  const kp = (await subtle().generateKey({ name: "X25519" }, false, ["deriveBits"])) as CryptoKeyPair;
  const id = { privateKey: kp.privateKey, publicKeyB64: b64e(new Uint8Array(await subtle().exportKey("raw", kp.publicKey))) };
  await putCryptoKey(tempName(userId), id.privateKey);
  await putSecretJson(tempName(userId), { public_key: id.publicKeyB64 });
  return id;
}
export async function loadTempIdentity(userId: string): Promise<Identity | null> {
  const privateKey = await getCryptoKey(tempName(userId));
  const meta = await getSecretJson<{ public_key: string }>(tempName(userId));
  return privateKey && meta ? { privateKey, publicKeyB64: meta.public_key } : null;
}
export async function clearTempIdentity(userId: string): Promise<void> {
  await deleteCryptoKey(tempName(userId));
  await deleteSecret(tempName(userId));
}
