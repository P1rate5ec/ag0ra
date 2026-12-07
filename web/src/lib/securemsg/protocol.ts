/**
 * Agora secure messaging, suite `agora-e2e/v1`. Byte-exact with the Python reference
 * services/agora/modules/securemsg/protocol.py (README "Protocol"). Cross-checked by fixtures in both directions.
 *
 * Libraries, no home-made primitives:
 * - X-Wing KEM (ML-KEM-768 + X25519): @noble/post-quantum `ml_kem768_x25519` (implements draft-connolly-cfrg-xwing-kem).
 * - ML-DSA-65: @noble/post-quantum. Ed25519: @noble/curves. SHA-2/SHA-3/HKDF: @noble/hashes.
 * - AES-256-GCM: WebCrypto.
 * CAUTION: @noble/post-quantum is self-audited only (README, 2026). It needs an outside audit before launch.
 *
 * Every failure throws E2EError and the caller must show nothing from that message 
 */
import { ed25519 } from "@noble/curves/ed25519.js";
import { hkdf } from "@noble/hashes/hkdf.js";
import { sha256, sha512 } from "@noble/hashes/sha2.js";
import { ml_dsa65 } from "@noble/post-quantum/ml-dsa.js";
import { ml_kem768_x25519 as xwing } from "@noble/post-quantum/hybrid.js";

export const SUITE = "agora-e2e/v1";
export const PAD_BUCKETS = [256, 1024, 4096, 16384, 65536, 262144];
const enc = new TextEncoder();
const dec = new TextDecoder("utf-8", { fatal: true });

export class E2EError extends Error {}

type Bytes = Uint8Array<ArrayBuffer>;
export interface HybridSig { ed25519: string; mldsa65: string }
export interface Bundle {
  suite: string;
  ik_ed25519: string;
  ik_mldsa65: string;
  prekey: { id: string; pk: string; sig: HybridSig };
}
export interface WrappedKey { prekey: string; kem_ct: string; nonce: string; ct: string }
export interface Header { v: 1; suite: string; conv: string; msg: string }
export interface Outgoing {
  mode: string;
  header: Header;
  nonce: string;
  ciphertext: string;
  deliveries: { device_id: string; wrapped_key: WrappedKey }[];
}
export interface InboxItem { header: Header; nonce: string; ciphertext: string; wrapped_key: WrappedKey; sender_user_id?: string }
export interface Inner { from_user: string; from_device: string; sent: number; body: string; recipients: string[] }

/** Private device state. Keep it only on the device (IndexedDB, wrapped with a passphrase or a non-extractable key). */
export interface DeviceState {
  user_id: string;
  device_id: string;
  ed_seed: string; // 32 bytes b64
  pq_seed: string; // 32 bytes b64 (ML-DSA-65 seed)
  prekeys: Record<string, string>; // prekey id -> X-Wing seed (32 bytes b64), insertion-ordered
  current_prekey: string;
}

export function b64e(b: Uint8Array): string {
  let s = "";
  for (const x of b) s += String.fromCharCode(x);
  return btoa(s);
}
export function b64d(s: string): Bytes {
  if (typeof s !== "string" || !/^[A-Za-z0-9+/]*={0,2}$/.test(s) || s.length % 4 !== 0) throw new E2EError("bad base64");
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}
function cat(...parts: Uint8Array[]): Bytes {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let o = 0;
  for (const p of parts) { out.set(p, o); o += p.length; }
  return out;
}
function rand(n: number): Bytes {
  return crypto.getRandomValues(new Uint8Array(n));
}
function urlsafe(b: Uint8Array): string {
  return b64e(b).replace(/\+/g, "-").replace(/\//g, "_");
}

/** Same bytes as Python json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False). */
export function canonical(v: unknown): Bytes {
  const walk = (x: unknown): unknown => {
    if (Array.isArray(x)) return x.map(walk);
    if (x && typeof x === "object") {
      const o: Record<string, unknown> = {};
      for (const k of Object.keys(x as object).sort()) o[k] = walk((x as Record<string, unknown>)[k]);
      return o;
    }
    return x;
  };
  return enc.encode(JSON.stringify(walk(v)));
}

async function aesKey(raw: Uint8Array): Promise<CryptoKey> {
  return crypto.subtle.importKey("raw", raw as Bytes, "AES-GCM", false, ["encrypt", "decrypt"]);
}
async function seal(key: Uint8Array, nonce: Uint8Array, data: Uint8Array, aad: Uint8Array): Promise<Bytes> {
  const k = await aesKey(key);
  return new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv: nonce as Bytes, additionalData: aad as Bytes }, k, data as Bytes));
}
async function open(key: Uint8Array, nonce: Uint8Array, data: Uint8Array, aad: Uint8Array): Promise<Bytes> {
  const k = await aesKey(key);
  return new Uint8Array(await crypto.subtle.decrypt({ name: "AES-GCM", iv: nonce as Bytes, additionalData: aad as Bytes }, k, data as Bytes));
}

const prekeyMsg = (id: string, pk: Uint8Array) => cat(enc.encode(`agora-e2e/v1|prekey|${id}|`), pk);
const wrapInfo = (device: string, prekey: string) => enc.encode(`agora-e2e/v1|wrap|${device}|${prekey}`);
const sigMsg = (aad: Uint8Array, inner: Inner) => cat(enc.encode("agora-e2e/v1|msg|"), sha256(aad), sha256(canonical(inner)));

function hybridSign(st: DeviceState, msg: Uint8Array): HybridSig {
  const pq = ml_dsa65.keygen(b64d(st.pq_seed));
  return { ed25519: b64e(ed25519.sign(msg, b64d(st.ed_seed))), mldsa65: b64e(ml_dsa65.sign(msg, pq.secretKey)) };
}
export function hybridVerify(edPub: string, pqPub: string, msg: Uint8Array, sig: HybridSig): boolean {
  try {
    return ed25519.verify(b64d(sig.ed25519), msg, b64d(edPub)) && ml_dsa65.verify(b64d(sig.mldsa65), msg, b64d(pqPub));
  } catch {
    return false;
  }
}

export function verifyBundle(b: Bundle): boolean {
  try {
    if (b.suite !== SUITE) return false;
    const pk = b64d(b.prekey.pk);
    if (b64d(b.ik_ed25519).length !== 32 || b64d(b.ik_mldsa65).length !== 1952 || pk.length !== 1216) return false;
    if (b.prekey.id.length < 1 || b.prekey.id.length > 64) return false;
    return hybridVerify(b.ik_ed25519, b.ik_mldsa65, prekeyMsg(b.prekey.id, pk), b.prekey.sig);
  } catch {
    return false;
  }
}

export function newDevice(userId: string): DeviceState {
  const st: DeviceState = { user_id: userId, device_id: "", ed_seed: b64e(rand(32)), pq_seed: b64e(rand(32)), prekeys: {}, current_prekey: "" };
  return rotatePrekey(st);
}

/** New signed prekey; erase seeds older than the newest `keep` (bounds the forward-secrecy window). */
export function rotatePrekey(st: DeviceState, keep = 3): DeviceState {
  const id = urlsafe(rand(12));
  const prekeys = { ...st.prekeys, [id]: b64e(rand(32)) };
  const ids = Object.keys(prekeys);
  for (const old of ids.slice(0, Math.max(0, ids.length - keep))) delete prekeys[old];
  return { ...st, prekeys, current_prekey: id };
}

export function deviceBundle(st: DeviceState): Bundle {
  const seed = st.prekeys[st.current_prekey];
  if (!seed) throw new E2EError("no current prekey");
  const pk = xwing.keygen(b64d(seed)).publicKey;
  return {
    suite: SUITE,
    ik_ed25519: b64e(ed25519.getPublicKey(b64d(st.ed_seed))),
    ik_mldsa65: b64e(ml_dsa65.keygen(b64d(st.pq_seed)).publicKey),
    prekey: { id: st.current_prekey, pk: b64e(pk), sig: hybridSign(st, prekeyMsg(st.current_prekey, pk)) },
  };
}

export function pad(data: Uint8Array): Bytes {
  const size = PAD_BUCKETS.find((b) => b >= data.length + 4);
  if (size === undefined) throw new E2EError("message too large");
  const out = new Uint8Array(size);
  new DataView(out.buffer).setUint32(0, data.length);
  out.set(data, 4);
  return out;
}
export function unpad(data: Uint8Array): Bytes {
  if (!PAD_BUCKETS.includes(data.length)) throw new E2EError("bad padding");
  const n = new DataView(data.buffer, data.byteOffset).getUint32(0);
  if (n > data.length - 4 || data.subarray(4 + n).some((x) => x !== 0)) throw new E2EError("bad padding");
  return data.slice(4, 4 + n);
}

export async function encryptMessage(
  sender: DeviceState, convId: string, body: string, recipients: Record<string, Bundle>, sent: number,
): Promise<Outgoing> {
  const header: Header = { v: 1, suite: SUITE, conv: convId, msg: urlsafe(rand(16)) };
  const aad = canonical(header);
  const inner: Inner = { from_user: sender.user_id, from_device: sender.device_id, sent: Math.floor(sent), body, recipients: Object.keys(recipients).sort() };
  const signed = { ...inner, sig: hybridSign(sender, sigMsg(aad, inner)) };
  const k = rand(32);
  const nonce = rand(12);
  const ct = await seal(k, nonce, pad(canonical(signed)), aad);
  const deliveries: Outgoing["deliveries"] = [];
  for (const deviceId of Object.keys(recipients).sort()) {
    const b = recipients[deviceId];
    if (!b || !verifyBundle(b)) throw new E2EError("recipient bundle failed verification");
    const { cipherText, sharedSecret } = xwing.encapsulate(b64d(b.prekey.pk));
    const kek = hkdf(sha256, sharedSecret, sha256(aad), wrapInfo(deviceId, b.prekey.id), 32);
    const wn = rand(12);
    deliveries.push({ device_id: deviceId, wrapped_key: { prekey: b.prekey.id, kem_ct: b64e(cipherText), nonce: b64e(wn), ct: b64e(await seal(kek, wn, k, aad)) } });
  }
  return { mode: SUITE, header, nonce: b64e(nonce), ciphertext: b64e(ct), deliveries };
}

/** Open one inbox item. `senderBundles`: device_id -> bundle of the claimed sender's devices. */
export async function decryptMessage(me: DeviceState, item: InboxItem, senderBundles: Record<string, Bundle>): Promise<Inner> {
  try {
    const h = item.header;
    if (h.v !== 1 || h.suite !== SUITE) throw new E2EError("unknown suite");
    const aad = canonical(h);
    const w = item.wrapped_key;
    const seed = me.prekeys[w.prekey];
    if (!seed) throw new E2EError("prekey not held");
    const kemCt = b64d(w.kem_ct);
    if (kemCt.length !== 1120) throw new E2EError("bad kem ciphertext");
    const ss = xwing.decapsulate(kemCt, b64d(seed));
    const kek = hkdf(sha256, ss, sha256(aad), wrapInfo(me.device_id, w.prekey), 32);
    const k = await open(kek, b64d(w.nonce), b64d(w.ct), aad);
    const parsed = JSON.parse(dec.decode(unpad(await open(k, b64d(item.nonce), b64d(item.ciphertext), aad))));
    const { sig, ...inner } = parsed as Inner & { sig: HybridSig };
    const sb = senderBundles[inner.from_device];
    if (!sb || !hybridVerify(sb.ik_ed25519, sb.ik_mldsa65, sigMsg(aad, inner), sig)) throw new E2EError("bad signature");
    if (item.sender_user_id !== undefined && item.sender_user_id !== inner.from_user) throw new E2EError("sender mismatch");
    if (!inner.recipients.includes(me.device_id)) throw new E2EError("not addressed to this device");
    return inner;
  } catch (e) {
    if (e instanceof E2EError) throw e;
    throw new E2EError("message rejected");
  }
}

function cmpBytes(a: Uint8Array, b: Uint8Array): number {
  const n = Math.min(a.length, b.length);
  for (let i = 0; i < n; i++) {
    const d = (a[i] ?? 0) - (b[i] ?? 0);
    if (d !== 0) return d;
  }
  return a.length - b.length;
}

function fingerprint(userId: string, bundles: Bundle[]): Bytes {
  const keys = bundles.map((b) => cat(b64d(b.ik_ed25519), b64d(b.ik_mldsa65)));
  keys.sort(cmpBytes);
  let h: Uint8Array = enc.encode(`agora-e2e/v1|fp|${userId}`);
  for (const k of keys) h = sha512(cat(h, k));
  return sha512(h).slice(0, 30);
}

/** 60 digits, identical on both sides. Compare in person or by QR before trusting a contact. */
export function safetyNumber(userA: string, bundlesA: Bundle[], userB: string, bundlesB: Bundle[]): string {
  const fps = [fingerprint(userA, bundlesA), fingerprint(userB, bundlesB)].sort(cmpBytes);
  const out: string[] = [];
  for (const fp of fps) {
    for (let i = 0; i < 30; i += 5) {
      let n = 0n;
      for (const x of fp.subarray(i, i + 5)) n = (n << 8n) | BigInt(x);
      out.push((n % 100000n).toString().padStart(5, "0"));
    }
  }
  return out.join(" ");
}
