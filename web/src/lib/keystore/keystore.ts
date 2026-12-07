/**
 * Device keystore for private key material (Vault identity, Secure-messages device state and OpenPGP keys).
 *
 * - Storage is IndexedDB (database `agora-keys`), never localStorage/sessionStorage.
 * - Each device has one AES-256-GCM "device key" created with `extractable: false` and kept in IndexedDB as a
 *   CryptoKey object: script can use it in this origin but cannot read its bytes, so stolen IndexedDB files or a copy of
 *   the stored records are useless off this browser profile.
 * - Secrets WebCrypto cannot hold natively (ML-KEM/ML-DSA/X-Wing seeds, OpenPGP armored keys, passphrase-wrapped
 *   vault identities) are sealed with the device key (AES-GCM, AAD = record name) before they are stored.
 * - CryptoKeys WebCrypto can hold natively should be stored non-extractable with `putCryptoKey`.
 *
 * Limits (docs/security/WEB_CLIENT.md): script running in this origin (an XSS, or a malicious server-delivered
 * bundle) can still *use* the device key while it runs. The CSP (src/proxy.ts) is the guard against that.
 */
const DB_NAME = "agora-keys";
const STORE = "kv";
const DEVICE_KEY = "device-key/v1";
const enc = new TextEncoder();

type Bytes = Uint8Array<ArrayBuffer>;
interface Sealed { v: 1; iv: Bytes; ct: Bytes }

export class KeystoreUnavailable extends Error {}

function idb(): IDBFactory {
  const f = globalThis.indexedDB;
  if (!f) throw new KeystoreUnavailable("This browser cannot store keys (IndexedDB is unavailable or blocked)");
  return f;
}

let dbPromise: Promise<IDBDatabase> | null = null;
function open(): Promise<IDBDatabase> {
  if (dbPromise) return dbPromise;
  const p = new Promise<IDBDatabase>((resolve, reject) => {
    const req = idb().open(DB_NAME, 1);
    req.onupgradeneeded = () => { req.result.createObjectStore(STORE); };
    req.onsuccess = () => {
      const db = req.result;
      db.onversionchange = () => { db.close(); dbPromise = null; };
      resolve(db);
    };
    req.onerror = () => reject(req.error ?? new KeystoreUnavailable("Could not open the key store"));
  });
  dbPromise = p;
  p.catch(() => { dbPromise = null; });
  return p;
}

async function tx<T>(mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await open();
  return new Promise<T>((resolve, reject) => {
    const t = db.transaction(STORE, mode);
    const req = fn(t.objectStore(STORE));
    t.oncomplete = () => resolve(req.result);
    t.onerror = () => reject(t.error ?? req.error);
    t.onabort = () => reject(t.error ?? new Error("Key store transaction aborted"));
  });
}

const rawGet = (k: string) => tx<unknown>("readonly", (s) => s.get(k));
const rawPut = (k: string, v: unknown) => tx<IDBValidKey>("readwrite", (s) => s.put(v, k));
const rawDel = (k: string) => tx<undefined>("readwrite", (s) => s.delete(k));

/** Close the connection (tests reset the fake IndexedDB between cases). */
export async function closeKeystore(): Promise<void> {
  const p = dbPromise;
  dbPromise = null;
  deviceKeyPromise = null;
  if (p) (await p.catch(() => null))?.close();
}

let deviceKeyPromise: Promise<CryptoKey> | null = null;
/** The device's non-extractable AES-GCM key, created on first use. */
export function deviceKey(): Promise<CryptoKey> {
  if (deviceKeyPromise) return deviceKeyPromise;
  const p = (async () => {
    const existing = await rawGet(DEVICE_KEY);
    if (existing instanceof CryptoKey) return existing;
    const k = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
    // add() (not put) so two tabs racing to create the key cannot overwrite each other's; the loser re-reads.
    try {
      await tx<IDBValidKey>("readwrite", (s) => s.add(k, DEVICE_KEY));
      return k;
    } catch {
      const again = await rawGet(DEVICE_KEY);
      if (again instanceof CryptoKey) return again;
      throw new KeystoreUnavailable("Could not create the device key");
    }
  })();
  deviceKeyPromise = p;
  p.catch(() => { deviceKeyPromise = null; });
  return p;
}

function recordName(name: string): string {
  if (!name || name === DEVICE_KEY || name.startsWith("device-key/")) throw new Error("Reserved key store name");
  return `secret/${name}`;
}

/** Seal `bytes` with the device key and store them under `name`. */
export async function putSecret(name: string, bytes: Uint8Array): Promise<void> {
  const k = await deviceKey();
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData: enc.encode(name) }, k, bytes as Bytes));
  const rec: Sealed = { v: 1, iv, ct };
  await rawPut(recordName(name), rec);
}

/** Read and unseal a secret, or null when there is none. Throws if the record was tampered with or moved. */
export async function getSecret(name: string): Promise<Bytes | null> {
  const rec = (await rawGet(recordName(name))) as Sealed | undefined;
  if (!rec) return null;
  const k = await deviceKey();
  try {
    return new Uint8Array(await crypto.subtle.decrypt({ name: "AES-GCM", iv: rec.iv, additionalData: enc.encode(name) }, k, rec.ct));
  } catch {
    throw new Error("Stored key could not be opened on this device");
  }
}

export async function deleteSecret(name: string): Promise<void> {
  await rawDel(recordName(name));
}

export async function putSecretJson(name: string, value: unknown): Promise<void> {
  await putSecret(name, enc.encode(JSON.stringify(value)));
}

export async function getSecretJson<T>(name: string): Promise<T | null> {
  const b = await getSecret(name);
  return b ? (JSON.parse(new TextDecoder().decode(b)) as T) : null;
}

/** Store a CryptoKey object as-is. Refuses extractable private/secret keys: import them non-extractable first. */
export async function putCryptoKey(name: string, key: CryptoKey): Promise<void> {
  if (key.extractable && key.type !== "public") throw new Error("Store private keys non-extractable");
  await rawPut(`cryptokey/${name}`, key);
}

export async function getCryptoKey(name: string): Promise<CryptoKey | null> {
  const k = await rawGet(`cryptokey/${name}`);
  return k instanceof CryptoKey ? k : null;
}

export async function deleteCryptoKey(name: string): Promise<void> {
  await rawDel(`cryptokey/${name}`);
}

/**
 * One-time migration: if `localStorageKey` holds a value, seal it into the keystore under `name` (unless the keystore
 * already has one, which wins), then remove it from localStorage. Returns true when something was migrated.
 */
export async function migrateFromLocalStorage(localStorageKey: string, name: string): Promise<boolean> {
  let legacy: string | null = null;
  try { legacy = globalThis.localStorage?.getItem(localStorageKey) ?? null; } catch { return false; }
  if (legacy === null) return false;
  if ((await getSecret(name)) === null) await putSecret(name, enc.encode(legacy));
  // Only delete after the sealed copy is committed and reads back.
  if ((await getSecret(name)) === null) return false;
  globalThis.localStorage.removeItem(localStorageKey);
  return true;
}
