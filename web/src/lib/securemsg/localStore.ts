/**
 * Device storage for secure messages. Everything secret (device private keys, the local message archive, the list of
 * contacts you verified) lives in ONE blob sealed with a key derived from your passphrase (PBKDF2-SHA256, 310 000
 * rounds, AES-256-GCM) and kept in this browser's localStorage. Nothing in here is ever sent to Agora.
 * The derived key is a non-extractable WebCrypto key held in memory only while the device is unlocked.
 */
import { b64d, b64e } from "./protocol";

export interface KeyValueStore {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export interface SealedBlob {
  v: 1;
  kdf: "pbkdf2-sha256";
  iterations: number;
  salt: string;
  nonce: string;
  ct: string;
  user_id: string;
  device_id: string;
  mode: string;
}

export const ITERATIONS = 310_000;
export const MIN_PASSPHRASE = 12;
const AAD = new TextEncoder().encode("agora-securemsg/local-v1");
const KEY_PREFIX = "agora.securemsg.device.";

function rand(n: number): Uint8Array<ArrayBuffer> {
  return crypto.getRandomValues(new Uint8Array(n));
}

export async function deriveKey(passphrase: string, salt: Uint8Array<ArrayBuffer>, iterations: number): Promise<CryptoKey> {
  const base = await crypto.subtle.importKey("raw", new TextEncoder().encode(passphrase), "PBKDF2", false, ["deriveKey"]);
  return crypto.subtle.deriveKey({ name: "PBKDF2", hash: "SHA-256", salt, iterations }, base,
    { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
}

export interface Opened<T> { data: T; key: CryptoKey; salt: string; iterations: number }

export async function seal<T>(key: CryptoKey, salt: string, iterations: number, data: T,
  meta: { user_id: string; device_id: string; mode: string }): Promise<SealedBlob> {
  const nonce = rand(12);
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv: nonce, additionalData: AAD }, key,
    new TextEncoder().encode(JSON.stringify(data))));
  return { v: 1, kdf: "pbkdf2-sha256", iterations, salt, nonce: b64e(nonce), ct: b64e(ct), ...meta };
}

export async function sealNew<T>(passphrase: string, data: T, meta: { user_id: string; device_id: string; mode: string },
  iterations = ITERATIONS): Promise<{ blob: SealedBlob; key: CryptoKey }> {
  if (passphrase.length < MIN_PASSPHRASE) throw new Error(`Use a passphrase of at least ${MIN_PASSPHRASE} characters`);
  const salt = rand(16);
  const key = await deriveKey(passphrase, salt, iterations);
  return { blob: await seal(key, b64e(salt), iterations, data, meta), key };
}

export async function open<T>(blob: SealedBlob, passphrase: string): Promise<Opened<T>> {
  const key = await deriveKey(passphrase, b64d(blob.salt), blob.iterations);
  try {
    const pt = await crypto.subtle.decrypt({ name: "AES-GCM", iv: b64d(blob.nonce), additionalData: AAD }, key, b64d(blob.ct));
    return { data: JSON.parse(new TextDecoder().decode(pt)) as T, key, salt: blob.salt, iterations: blob.iterations };
  } catch {
    throw new Error("Wrong passphrase, or this device's storage is damaged");
  }
}

export function loadBlob(store: KeyValueStore, userId: string): SealedBlob | null {
  const raw = store.getItem(KEY_PREFIX + userId);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as SealedBlob;
  } catch {
    return null;
  }
}
export function saveBlob(store: KeyValueStore, userId: string, blob: SealedBlob): void {
  store.setItem(KEY_PREFIX + userId, JSON.stringify(blob));
}
export function forgetBlob(store: KeyValueStore, userId: string): void {
  store.removeItem(KEY_PREFIX + userId);
}

/** In-memory store for tests and for browsers that block localStorage. */
export function memoryStore(): KeyValueStore {
  const m = new Map<string, string>();
  return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => void m.set(k, v), removeItem: (k) => void m.delete(k) };
}
