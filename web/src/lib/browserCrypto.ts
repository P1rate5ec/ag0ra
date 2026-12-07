// Browser-side crypto for registry forms (SubtleCrypto only; nothing here sends data anywhere).

function toB64(buf: ArrayBuffer | Uint8Array): string {
  const bytes = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s);
}

function toHex(buf: ArrayBuffer): string {
  return Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, "0")).join("");
}

async function readBytes(file: Blob): Promise<ArrayBuffer> {
  if (typeof file.arrayBuffer === "function") return file.arrayBuffer();
  return new Response(file).arrayBuffer();
}

/** SHA-256 of a file, lowercase hex. The file stays on the device. */
export async function sha256Hex(file: Blob): Promise<string> {
  return toHex(await crypto.subtle.digest("SHA-256", await readBytes(file)));
}

/** A random key of `n` bytes, base64. */
export function randomKeyB64(n = 32): string {
  return toB64(crypto.getRandomValues(new Uint8Array(n)));
}

/**
 * Encrypt a file with a fresh AES-256-GCM key. Returns the ciphertext (12-byte IV followed by the GCM output), its
 * SHA-256 (hex) and the raw key (base64). The caller stores the ciphertext; only the hash and the key go to the API.
 */
export async function encryptFile(file: Blob): Promise<{ ciphertext: Blob; sha256: string; keyB64: string }> {
  const raw = crypto.getRandomValues(new Uint8Array(32));
  const key = await crypto.subtle.importKey("raw", raw, { name: "AES-GCM" }, false, ["encrypt"]);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, await readBytes(file)));
  const out = new Uint8Array(iv.length + ct.length);
  out.set(iv);
  out.set(ct, iv.length);
  return { ciphertext: new Blob([out]), sha256: toHex(await crypto.subtle.digest("SHA-256", out)), keyB64: toB64(raw) };
}

/**
 * A new X25519 key pair made in this browser: the public key as base64 of its 32 raw bytes (what the API stores) and
 * the private key as base64 PKCS#8 for the user to keep. Throws where the browser has no X25519 in SubtleCrypto.
 */
export async function x25519KeyPair(): Promise<{ publicB64: string; privatePkcs8B64: string }> {
  const pair = (await crypto.subtle.generateKey({ name: "X25519" }, true, ["deriveBits"])) as CryptoKeyPair;
  const pub = await crypto.subtle.exportKey("raw", pair.publicKey);
  const priv = await crypto.subtle.exportKey("pkcs8", pair.privateKey);
  return { publicB64: toB64(pub), privatePkcs8B64: toB64(priv) };
}

/** Save a blob as a file download. */
export function download(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
