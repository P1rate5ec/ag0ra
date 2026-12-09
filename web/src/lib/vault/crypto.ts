/**
 * Idea Vault client crypto, protocol `agora-vault/v1` (services/agora/modules/vault/README.md, byte-exact with
 * the Python reference protocol.py). X25519 + HKDF-SHA256 + AES-256-GCM, all through WebCrypto. The private key
 * never leaves the browser. At rest it is passphrase-wrapped (PBKDF2-SHA256 -> AES-256-GCM) and that blob is sealed again
 * with the device's non-extractable key in IndexedDB (src/lib/keystore). Once unlocked it is held only as a
 * non-extractable CryptoKey, so page script can use it but cannot export it. Older copies in localStorage are moved
 * to IndexedDB on first load and deleted.
 *
 * Content commitment (`hmac-sha256-salted/v2`, Kimi H3): each entry gets a fresh 32-byte salt, and the sealed value
 * is HMAC-SHA256(key = salt, "agora-vault/v2|commit|" || plaintext). The salt is stored only inside the entry's
 * encrypted_meta (under K), so the seal the server keeps cannot be tested against guessed content. To prove content
 * to someone, reveal the plaintext and that entry's salt (verifyCommitment). The old unkeyed SHA-256 is "sha256".
 */
import { deleteSecret, getSecretJson, migrateFromLocalStorage, putSecretJson } from "@/lib/keystore/keystore";

export const ALG = "x25519-hkdf-sha256-aes256gcm";
const enc = new TextEncoder();
const CONTENT_AAD = enc.encode("agora-vault/v1|content");
const META_AAD = enc.encode("agora-vault/v1|meta");
const WRAP_INFO = enc.encode("agora-vault/v1|wrap");
export const COMMIT_V2 = "hmac-sha256-salted/v2";
export const COMMIT_LEGACY = "sha256";
const COMMIT_DOMAIN = enc.encode("agora-vault/v2|commit|");
const SALT_LEN = 32;

export interface Envelope {
  v: 1;
  alg: string;
  epk: string;
  nonce: string;
  ct: string;
}
export interface Identity {
  privateKey: CryptoKey;
  publicKeyB64: string;
}

function subtle(): SubtleCrypto {
  const c = globalThis.crypto;
  if (!c?.subtle) throw new Error("WebCrypto is not available in this browser");
  return c.subtle;
}
type Bytes = Uint8Array<ArrayBuffer>;
export function randomBytes(n: number): Bytes {
  return globalThis.crypto.getRandomValues(new Uint8Array(n));
}

export function b64e(b: Uint8Array): string {
  let s = "";
  for (const x of b) s += String.fromCharCode(x);
  return btoa(s);
}
export function b64d(s: string): Bytes {
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}
const b64url = (b: Uint8Array) => b64e(b).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const fromB64url = (s: string) => b64d(s.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (s.length % 4)) % 4));
function concat(a: Uint8Array, b: Uint8Array): Bytes {
  const out = new Uint8Array(a.length + b.length);
  out.set(a);
  out.set(b, a.length);
  return out;
}

export async function sha256Hex(data: Uint8Array): Promise<string> {
  const h = new Uint8Array(await subtle().digest("SHA-256", data as Bytes));
  return Array.from(h, (x) => x.toString(16).padStart(2, "0")).join("");
}

const toHex = (b: Uint8Array) => Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");

/** v2 content commitment: hex HMAC-SHA256 keyed with the entry's secret 32-byte salt. */
export async function commitment(plaintext: Uint8Array, salt: Uint8Array): Promise<string> {
  if (salt.length !== SALT_LEN) throw new Error("commit salt must be 32 bytes");
  const key = await subtle().importKey("raw", salt as Bytes, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return toHex(new Uint8Array(await subtle().sign("HMAC", key, concat(COMMIT_DOMAIN, plaintext))));
}

/** Check revealed content (and, for v2, its salt) against a sealed commitment. */
export async function verifyCommitment(commitHex: string, plaintext: Uint8Array, salt: Uint8Array | null, alg: string = COMMIT_V2): Promise<boolean> {
  let expected: string;
  if (alg === COMMIT_LEGACY) expected = await sha256Hex(plaintext);
  else if (alg === COMMIT_V2 && salt && salt.length === SALT_LEN) expected = await commitment(plaintext, salt);
  else return false;
  return expected === commitHex.toLowerCase();
}

async function rawPublic(pub: CryptoKey): Promise<Bytes> {
  return new Uint8Array(await subtle().exportKey("raw", pub));
}

export async function generateIdentity(): Promise<Identity> {
  const kp = (await subtle().generateKey({ name: "X25519" }, true, ["deriveBits"])) as CryptoKeyPair;
  return { privateKey: kp.privateKey, publicKeyB64: b64e(await rawPublic(kp.publicKey)) };
}

/** Import an identity from raw 32-byte private key + public key (base64). Used for test vectors. */
export async function importIdentityRaw(privB64: string, pubB64: string): Promise<Identity> {
  const jwk: JsonWebKey = { kty: "OKP", crv: "X25519", d: b64url(b64d(privB64)), x: b64url(b64d(pubB64)) };
  const privateKey = await subtle().importKey("jwk", jwk, { name: "X25519" }, true, ["deriveBits"]);
  return { privateKey, publicKeyB64: pubB64 };
}

async function x25519(priv: CryptoKey, peerRaw: Bytes): Promise<Bytes> {
  const peer = await subtle().importKey("raw", peerRaw, { name: "X25519" }, false, []);
  return new Uint8Array(await subtle().deriveBits({ name: "X25519", public: peer }, priv, 256));
}

async function kek(shared: Bytes, epk: Bytes, rpk: Bytes): Promise<CryptoKey> {
  const ikm = await subtle().importKey("raw", shared, "HKDF", false, ["deriveKey"]);
  return subtle().deriveKey(
    { name: "HKDF", hash: "SHA-256", salt: concat(epk, rpk), info: WRAP_INFO },
    ikm,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"],
  );
}

async function aesKey(raw: Bytes): Promise<CryptoKey> {
  return subtle().importKey("raw", raw, { name: "AES-GCM" }, false, ["encrypt", "decrypt"]);
}
async function gcmEncrypt(key: CryptoKey, nonce: Bytes, data: Bytes, aad: Bytes): Promise<Bytes> {
  return new Uint8Array(await subtle().encrypt({ name: "AES-GCM", iv: nonce, additionalData: aad }, key, data));
}
async function gcmDecrypt(key: CryptoKey, nonce: Bytes, data: Bytes, aad: Bytes): Promise<Bytes> {
  return new Uint8Array(await subtle().decrypt({ name: "AES-GCM", iv: nonce, additionalData: aad }, key, data));
}

/** Wrap entry key K to a recipient X25519 public key (base64 raw). */
export async function wrapKey(entryKey: Bytes, recipientPubB64: string): Promise<Envelope> {
  const rpk = b64d(recipientPubB64);
  if (rpk.length !== 32) throw new Error("Invalid public key");
  const eph = (await subtle().generateKey({ name: "X25519" }, true, ["deriveBits"])) as CryptoKeyPair;
  const epk = await rawPublic(eph.publicKey);
  const k = await kek(await x25519(eph.privateKey, rpk), epk, rpk);
  const nonce = randomBytes(12);
  const ct = await gcmEncrypt(k, nonce, entryKey, concat(epk, rpk));
  return { v: 1, alg: ALG, epk: b64e(epk), nonce: b64e(nonce), ct: b64e(ct) };
}

export async function unwrapKey(env: Envelope, id: Identity): Promise<Bytes> {
  if (env.alg !== ALG) throw new Error(`Unsupported envelope algorithm ${env.alg}`);
  const epk = b64d(env.epk);
  const rpk = b64d(id.publicKeyB64);
  const k = await kek(await x25519(id.privateKey, epk), epk, rpk);
  return gcmDecrypt(k, b64d(env.nonce), b64d(env.ct), concat(epk, rpk));
}

export interface EntryBody {
  ciphertext: string;
  nonce: string;
  /** The content commitment (field name kept for API compatibility); see commit_alg. */
  sha256: string;
  commit_alg: typeof COMMIT_V2;
  owner_wrapped_key: Envelope;
  kind: string;
  /** Always present: carries the commitment salt (and the title, if any). */
  encrypted_meta: { nonce: string; ct: string };
}

/** Encrypt a new entry for POST /v1/vault/entries. Returns the body and K (keep K only in memory). */
export async function encryptEntry(plaintext: string, ownerPubB64: string, opts: { kind?: string; title?: string } = {}): Promise<{ body: EntryBody; key: Bytes }> {
  const pt = enc.encode(plaintext);
  const key = randomBytes(32);
  const ak = await aesKey(key);
  const nonce = randomBytes(12);
  const salt = randomBytes(SALT_LEN);
  const meta: Record<string, string> = { commit_salt: b64e(salt) };
  if (opts.title) meta.title = opts.title;
  const mn = randomBytes(12);
  const body: EntryBody = {
    ciphertext: b64e(await gcmEncrypt(ak, nonce, pt, CONTENT_AAD)),
    nonce: b64e(nonce),
    sha256: await commitment(pt, salt),
    commit_alg: COMMIT_V2,
    owner_wrapped_key: await wrapKey(key, ownerPubB64),
    kind: opts.kind ?? "idea",
    encrypted_meta: { nonce: b64e(mn), ct: b64e(await gcmEncrypt(ak, mn, enc.encode(JSON.stringify(meta)), META_AAD)) },
  };
  return { body, key };
}

/** The entry's commitment salt from its decrypted meta (null for legacy entries, which have none). */
export function commitSalt(meta: Record<string, unknown>): Bytes | null {
  return typeof meta.commit_salt === "string" ? b64d(meta.commit_salt) : null;
}

export async function decryptEntry(ciphertextB64: string, nonceB64: string, key: Bytes): Promise<string> {
  return new TextDecoder().decode(await gcmDecrypt(await aesKey(key), b64d(nonceB64), b64d(ciphertextB64), CONTENT_AAD));
}

export async function decryptMeta(meta: { nonce: string; ct: string }, key: Bytes): Promise<Record<string, unknown>> {
  const pt = await gcmDecrypt(await aesKey(key), b64d(meta.nonce), b64d(meta.ct), META_AAD);
  return JSON.parse(new TextDecoder().decode(pt)) as Record<string, unknown>;
}

/* ---------- passphrase-wrapped key export / local storage ---------- */

export interface WrappedIdentity {
  v: 1;
  kdf: "pbkdf2-sha256";
  iterations: number;
  salt: string;
  nonce: string;
  ct: string;
  public_key: string;
}

async function passKey(passphrase: string, salt: Bytes, iterations: number): Promise<CryptoKey> {
  const base = await subtle().importKey("raw", enc.encode(passphrase), "PBKDF2", false, ["deriveKey"]);
  return subtle().deriveKey({ name: "PBKDF2", hash: "SHA-256", salt, iterations }, base, { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
}

export async function exportIdentity(id: Identity, passphrase: string, iterations = 310_000): Promise<WrappedIdentity> {
  if (passphrase.length < 8) throw new Error("Use a passphrase of at least 8 characters");
  const jwk = await subtle().exportKey("jwk", id.privateKey);
  const salt = randomBytes(16);
  const nonce = randomBytes(12);
  const ct = await gcmEncrypt(await passKey(passphrase, salt, iterations), nonce, enc.encode(JSON.stringify(jwk)), enc.encode("agora-vault/v1|identity"));
  return { v: 1, kdf: "pbkdf2-sha256", iterations, salt: b64e(salt), nonce: b64e(nonce), ct: b64e(ct), public_key: id.publicKeyB64 };
}

/** A copy of `id` whose private key is non-extractable. Use it after the one-off exportIdentity at creation. */
export async function toNonExtractable(id: Identity): Promise<Identity> {
  if (!id.privateKey.extractable) return id;
  const jwk = await subtle().exportKey("jwk", id.privateKey);
  const privateKey = await subtle().importKey("jwk", jwk, { name: "X25519" }, false, ["deriveBits"]);
  return { privateKey, publicKeyB64: id.publicKeyB64 };
}

export async function importIdentity(w: WrappedIdentity, passphrase: string): Promise<Identity> {
  let jwkBytes: Bytes;
  try {
    jwkBytes = await gcmDecrypt(await passKey(passphrase, b64d(w.salt), w.iterations), b64d(w.nonce), b64d(w.ct), enc.encode("agora-vault/v1|identity"));
  } catch {
    throw new Error("Wrong passphrase or damaged key file");
  }
  const jwk = JSON.parse(new TextDecoder().decode(jwkBytes)) as JsonWebKey;
  // Non-extractable: once unlocked, page script can derive with the key but cannot read it out.
  const privateKey = await subtle().importKey("jwk", jwk, { name: "X25519" }, false, ["deriveBits"]);
  if (jwk.x && b64e(fromB64url(jwk.x)) !== w.public_key) throw new Error("Key file public key mismatch");
  return { privateKey, publicKeyB64: w.public_key };
}

const LEGACY_STORE = "agora.vault.identity"; // localStorage key prefix before IndexedDB (migrated, then deleted)
const secretName = (userId: string) => `vault/identity/${userId}`;

export async function saveWrappedIdentity(userId: string, w: WrappedIdentity): Promise<void> {
  await putSecretJson(secretName(userId), w);
  try { localStorage.removeItem(`${LEGACY_STORE}.${userId}`); } catch { /* storage blocked */ }
}
/** Remove this browser's copy of the member's key (review R2: only on the member's explicit request or on account
 * deletion; a normal sign-out keeps it, as on the phone). The registered public key on the server is untouched. */
export async function forgetWrappedIdentity(userId: string): Promise<void> {
  await deleteSecret(secretName(userId));
  try { localStorage.removeItem(`${LEGACY_STORE}.${userId}`); } catch { /* storage blocked */ }
}
export async function loadWrappedIdentity(userId: string): Promise<WrappedIdentity | null> {
  await migrateFromLocalStorage(`${LEGACY_STORE}.${userId}`, secretName(userId));
  return getSecretJson<WrappedIdentity>(secretName(userId));
}
