/**
 * The browser side of Agora secure messages: one device = keys made here + a sealed local archive (localStore.ts).
 * Private keys never leave this module except as an explicit, passphrase-locked key backup the member downloads.
 *
 * Modes: "openpgp" (the live default; openpgp.ts settings, every message signed then encrypted) and "agora-e2e/v1"
 * (the post-quantum suite in protocol.ts), which is only offered when GET /securemsg/config says `pq_enabled`.
 *
 * The plaintext of every message is a small signed envelope, so the server can neither see nor change it:
 *   {"t":"agora-msg/1","body":..,"to":[all participant user ids, sorted],"sent":<ms>,"expires_at":<ISO>|null}
 * Plain text from outside tools (no envelope) is shown as-is, as a two-person conversation.
 */
import type * as OpenPGP from "openpgp";
import type { securemsg as SecureApi, InboxItemWire, PublicDevice, Suite } from "@/lib/api/securemsg";
import {
  SUITE as PQ_SUITE, decryptMessage, deviceBundle, encryptMessage, newDevice, rotatePrekey, safetyNumber,
  type Bundle, type DeviceState,
} from "./protocol";
import { pgpSafetyNumber } from "./safety";
import { loadBlob, open, saveBlob, seal, sealNew, type KeyValueStore } from "./localStore";

export type Api = typeof SecureApi;
export const ENVELOPE = "agora-msg/1";
export const PREKEY_ROTATE_MS = 7 * 86400_000;
/** openpgp.js is loaded on first use: it is large, and it cannot even load inside jsdom (tests). */
async function pgp(): Promise<{ openpgp: typeof OpenPGP; config: Partial<OpenPGP.Config> }> {
  const openpgp = await import("openpgp");
  return { openpgp, config: { v6Keys: true, aeadProtect: true, preferredAEADAlgorithm: openpgp.enums.aead.ocb } };
}

export interface LocalMessage {
  id: string;
  conv: string;
  from_user: string;
  body: string;
  sent: number;
  outgoing: boolean;
  /** Disappearing message: deleted from this device at this time (set by the sender, inside the signed envelope). */
  expires_at: string | null;
  /** Outgoing only: when the server deletes copies nobody has picked up yet. */
  server_expires_at?: string;
}
export interface Conversation { conv: string; participants: string[]; updated: number }
export interface VaultData {
  v: 1;
  mode: Suite;
  user_id: string;
  device_id: string;
  created: number;
  pgp?: { privateKey: string; publicKey: string };
  pq?: DeviceState;
  prekey_rotated?: number;
  messages: LocalMessage[];
  conversations: Record<string, Conversation>;
  /** user id -> the safety number you compared with them. */
  verified: Record<string, string>;
}
export interface ContactKeys {
  user_id: string;
  devices: { device_id: string; fingerprint: string }[];
  safety_number: string | null;
  status: "verified" | "changed" | "unverified" | "no_devices";
}
interface Envelope { t: string; body: string; to: string[]; sent: number; expires_at: string | null }

export class SecureDevice {
  private constructor(
    private api: Api,
    private store: KeyValueStore,
    public data: VaultData,
    private key: CryptoKey,
    private salt: string,
    private iterations: number,
    private pgpKey: OpenPGP.PrivateKey | null,
  ) {}

  get userId(): string { return this.data.user_id; }
  get deviceId(): string { return this.data.device_id; }
  get mode(): Suite { return this.data.mode; }

  /** Make keys on this device, register only the public half, and seal everything locally. */
  static async create(o: {
    api: Api; store: KeyValueStore; userId: string; mode: Suite; passphrase: string; iterations?: number;
    importPrivateKey?: string; importPassphrase?: string;
  }): Promise<SecureDevice> {
    if (o.passphrase.length < 12) throw new Error("Use a passphrase of at least 12 characters");
    const now = Date.now();
    const base = { v: 1 as const, mode: o.mode, user_id: o.userId, device_id: "", created: now, messages: [], conversations: {}, verified: {} };
    let data: VaultData;
    let pgpKey: OpenPGP.PrivateKey | null = null;
    if (o.mode === "openpgp") {
      const { openpgp, config } = await pgp();
      let armoredPrivate: string;
      if (o.importPrivateKey) {
        const k = await openpgp.readPrivateKey({ armoredKey: o.importPrivateKey });
        const unlocked = k.isDecrypted() ? k : await openpgp.decryptKey({ privateKey: k, passphrase: o.importPassphrase ?? "" });
        armoredPrivate = (await openpgp.encryptKey({ privateKey: unlocked, passphrase: o.passphrase })).armor();
        pgpKey = unlocked;
      } else {
        // A neutral user id with no e-mail address: the public key does not say who you are.
        armoredPrivate = (await openpgp.generateKey({ type: "curve25519", userIDs: [{ name: "Agora member" }], passphrase: o.passphrase, format: "armored", config })).privateKey;
        pgpKey = await openpgp.decryptKey({ privateKey: await openpgp.readPrivateKey({ armoredKey: armoredPrivate }), passphrase: o.passphrase });
      }
      const publicKey = pgpKey.toPublic().armor();
      if (publicKey.includes("PRIVATE KEY")) throw new Error("refusing to upload a private key");
      const dev = await o.api.register({ suite: "openpgp", openpgp_key: publicKey });
      data = { ...base, device_id: dev.device_id, pgp: { privateKey: armoredPrivate, publicKey } };
    } else {
      const st = newDevice(o.userId);
      const dev = await o.api.register({ suite: PQ_SUITE, bundle: deviceBundle(st) });
      data = { ...base, device_id: dev.device_id, pq: { ...st, device_id: dev.device_id }, prekey_rotated: now };
    }
    const { blob, key } = await sealNew(o.passphrase, data, { user_id: o.userId, device_id: data.device_id, mode: o.mode }, o.iterations);
    saveBlob(o.store, o.userId, blob);
    return new SecureDevice(o.api, o.store, data, key, blob.salt, blob.iterations, pgpKey);
  }

  static async unlock(api: Api, store: KeyValueStore, userId: string, passphrase: string): Promise<SecureDevice> {
    const blob = loadBlob(store, userId);
    if (!blob) throw new Error("No secure-messages key on this device yet");
    const { data, key, salt, iterations } = await open<VaultData>(blob, passphrase);
    let pgpKey: OpenPGP.PrivateKey | null = null;
    if (data.pgp) {
      const { openpgp } = await pgp();
      pgpKey = await openpgp.decryptKey({ privateKey: await openpgp.readPrivateKey({ armoredKey: data.pgp.privateKey }), passphrase });
    }
    const d = new SecureDevice(api, store, data, key, salt, iterations, pgpKey);
    d.purgeExpired();
    return d;
  }

  async persist(): Promise<void> {
    const blob = await seal(this.key, this.salt, this.iterations, this.data, { user_id: this.userId, device_id: this.deviceId, mode: this.mode });
    saveBlob(this.store, this.userId, blob);
  }

  /** Drop disappearing messages whose time is up. Returns how many went. */
  purgeExpired(now = Date.now()): number {
    const before = this.data.messages.length;
    this.data.messages = this.data.messages.filter((m) => !m.expires_at || Date.parse(m.expires_at) > now);
    return before - this.data.messages.length;
  }

  conversations(): (Conversation & { last: LocalMessage | null })[] {
    return Object.values(this.data.conversations)
      .map((c) => ({ ...c, last: this.messages(c.conv).at(-1) ?? null }))
      .sort((a, b) => b.updated - a.updated);
  }

  messages(conv: string): LocalMessage[] {
    return this.data.messages.filter((m) => m.conv === conv).sort((a, b) => a.sent - b.sent);
  }

  async startConversation(participants: string[]): Promise<Conversation> {
    const others = [...new Set(participants)].filter((u) => u !== this.userId).sort();
    if (!others.length) throw new Error("Choose at least one person");
    const existing = Object.values(this.data.conversations).find((c) => c.participants.join(",") === others.join(","));
    if (existing) return existing;
    const { conv_id } = await this.api.newConversationId();
    const c = { conv: conv_id, participants: others, updated: Date.now() };
    this.data.conversations[conv_id] = c;
    await this.persist();
    return c;
  }

  private sameMode(devs: PublicDevice[] | undefined): PublicDevice[] {
    return (devs ?? []).filter((d) => d.suite === this.mode);
  }

  async send(conv: string, body: string, expiresInSeconds?: number): Promise<LocalMessage> {
    const c = this.data.conversations[conv];
    if (!c) throw new Error("Unknown conversation");
    if (!body.trim()) throw new Error("Write a message first");
    const { users } = await this.api.bundles([...c.participants, this.userId]);
    const missing = c.participants.filter((u) => !this.sameMode(users[u]).length);
    if (missing.length) throw new Error(`${missing.length === 1 ? "This person has" : "Some people have"} not set up secure messages on a device yet`);
    const sent = Date.now();
    const expires_at = expiresInSeconds ? new Date(sent + expiresInSeconds * 1000).toISOString() : null;
    const env: Envelope = { t: ENVELOPE, body, to: [...c.participants, this.userId].sort(), sent, expires_at };
    const text = JSON.stringify(env);
    const targets = [...c.participants.flatMap((u) => this.sameMode(users[u])),
      ...this.sameMode(users[this.userId]).filter((d) => d.device_id !== this.deviceId)];
    const msgId = crypto.randomUUID().replace(/-/g, "").slice(0, 22);
    let res: { id: string; expires_at: string };
    const extra = expiresInSeconds ? { expires_in_seconds: expiresInSeconds } : {};
    if (this.mode === "openpgp") {
      const { openpgp, config } = await pgp();
      const keys = [...targets, ...this.sameMode(users[this.userId])].map((d) => d.openpgp_key).filter((k): k is string => !!k);
      const encryptionKeys = await Promise.all([...new Set(keys)].map((k) => openpgp.readKey({ armoredKey: k })));
      const ciphertext = (await openpgp.encrypt({ message: await openpgp.createMessage({ text }), encryptionKeys, signingKeys: this.pgpKey!, format: "armored", config })) as string;
      res = await this.api.send({ mode: "openpgp", header: { v: 1, suite: "openpgp", conv, msg: msgId }, nonce: "", ciphertext,
        deliveries: targets.map((d) => ({ device_id: d.device_id })), ...extra });
    } else {
      const bundles: Record<string, Bundle> = Object.fromEntries(targets.map((d) => [d.device_id, d.bundle!]));
      const out = await encryptMessage(this.data.pq!, conv, text, bundles, Math.floor(sent / 1000));
      res = await this.api.send({ ...out, mode: PQ_SUITE, ...extra });
    }
    const m: LocalMessage = { id: msgId, conv, from_user: this.userId, body, sent, outgoing: true, expires_at, server_expires_at: res.expires_at };
    this.data.messages.push(m);
    c.updated = sent;
    await this.persist();
    return m;
  }

  /** Fetch, open and acknowledge (server deletes) everything waiting for this device. Bad items are dropped unseen. */
  async sync(): Promise<{ received: number; rejected: number }> {
    const { items } = await this.api.fetch(this.deviceId);
    if (!items.length) return { received: 0, rejected: 0 };
    const senders = [...new Set(items.map((i) => i.sender_user_id))];
    const { users } = await this.api.bundles(senders);
    let received = 0;
    let rejected = 0;
    for (const item of items) {
      try {
        const env = await this.openItem(item, this.sameMode(users[item.sender_user_id]));
        if (!env.to.includes(this.userId)) throw new Error("not addressed to me");
        if (this.data.messages.some((m) => m.id === item.header.msg && m.conv === item.header.conv)) continue;
        const conv = item.header.conv;
        const participants = [...new Set([...env.to, item.sender_user_id])].filter((u) => u !== this.userId).sort();
        const c = this.data.conversations[conv] ?? { conv, participants, updated: 0 };
        c.updated = Math.max(c.updated, env.sent);
        this.data.conversations[conv] = c;
        this.data.messages.push({ id: item.header.msg, conv, from_user: item.sender_user_id, body: env.body, sent: env.sent,
          outgoing: item.sender_user_id === this.userId, expires_at: env.expires_at });
        received++;
      } catch (e) {
        // The reason only (never content), so a member or developer can tell a bad signature from a missing key.
        console.warn("secure message discarded:", e instanceof Error ? e.message : "unknown error");
        rejected++;
      }
    }
    this.purgeExpired();
    await this.persist();
    await this.api.ack(this.deviceId, items.map((i) => i.delivery_id));
    return { received, rejected };
  }

  private async openItem(item: InboxItemWire, senderDevices: PublicDevice[]): Promise<Envelope> {
    if (!senderDevices.length) throw new Error("no sender keys");
    let text: string;
    let sent = Date.now();
    if (item.mode === "openpgp" && this.mode === "openpgp") {
      const { openpgp, config } = await pgp();
      const verificationKeys = await Promise.all(senderDevices.map((d) => openpgp.readKey({ armoredKey: d.openpgp_key! })));
      const { data } = await openpgp.decrypt({ message: await openpgp.readMessage({ armoredMessage: item.ciphertext }),
        verificationKeys, decryptionKeys: this.pgpKey!, expectSigned: true, config });
      text = data as string;
    } else if (item.mode === PQ_SUITE && this.mode === PQ_SUITE && item.wrapped_key) {
      const bundles = Object.fromEntries(senderDevices.map((d) => [d.device_id, d.bundle!]));
      const inner = await decryptMessage(this.data.pq!, { ...item, wrapped_key: item.wrapped_key }, bundles);
      text = inner.body;
      sent = inner.sent * 1000;
    } else {
      throw new Error("mode mismatch");
    }
    return parseEnvelope(text, item.sender_user_id, this.userId, sent);
  }

  /** Fingerprints and the safety number to compare with `userId` (in person, or over a call you trust). */
  async contactKeys(userId: string): Promise<ContactKeys> {
    const { users } = await this.api.bundles([userId, this.userId]);
    const theirs = this.sameMode(users[userId]);
    const mine = this.sameMode(users[this.userId]);
    const devices = await Promise.all(theirs.map(async (d) => ({ device_id: d.device_id, fingerprint: await deviceFingerprint(d) })));
    if (!theirs.length) return { user_id: userId, devices, safety_number: null, status: "no_devices" };
    let num: string;
    if (this.mode === "openpgp") {
      const myFps = await Promise.all(mine.map(deviceFingerprint));
      num = pgpSafetyNumber(this.userId, myFps, userId, devices.map((d) => d.fingerprint));
    } else {
      num = safetyNumber(this.userId, mine.map((d) => d.bundle!), userId, theirs.map((d) => d.bundle!));
    }
    const was = this.data.verified[userId];
    return { user_id: userId, devices, safety_number: num, status: !was ? "unverified" : was === num ? "verified" : "changed" };
  }

  async markVerified(userId: string, safetyNumber: string | null): Promise<void> {
    if (safetyNumber) this.data.verified[userId] = safetyNumber;
    else delete this.data.verified[userId];
    await this.persist();
  }

  /** Post-quantum mode: a fresh signed prekey about weekly (forward secrecy window). No-op for OpenPGP. */
  async rotateIfDue(now = Date.now()): Promise<boolean> {
    if (this.mode !== PQ_SUITE || !this.data.pq || now - (this.data.prekey_rotated ?? 0) < PREKEY_ROTATE_MS) return false;
    const st = rotatePrekey(this.data.pq);
    await this.api.rotatePrekey(this.deviceId, deviceBundle(st));
    this.data.pq = st;
    this.data.prekey_rotated = now;
    await this.persist();
    return true;
  }

  /** The passphrase-locked private key, for a backup or for use in another OpenPGP program. */
  keyBackup(): string | null {
    return this.data.pgp?.privateKey ?? null;
  }
}

export function parseEnvelope(text: string, sender: string, me: string, sent: number): Envelope {
  try {
    const v = JSON.parse(text) as Partial<Envelope>;
    if (v && v.t === ENVELOPE && typeof v.body === "string" && Array.isArray(v.to) && typeof v.sent === "number") {
      const exp = typeof v.expires_at === "string" && !Number.isNaN(Date.parse(v.expires_at)) ? v.expires_at : null;
      return { t: ENVELOPE, body: v.body, to: v.to.map(String), sent: v.sent, expires_at: exp };
    }
  } catch { /* plain text from another OpenPGP program */ }
  return { t: ENVELOPE, body: text, to: [sender, me], sent, expires_at: null };
}

export async function deviceFingerprint(d: PublicDevice): Promise<string> {
  if (d.openpgp_key) return (await (await pgp()).openpgp.readKey({ armoredKey: d.openpgp_key })).getFingerprint().toUpperCase();
  if (d.bundle) {
    const bytes = new TextEncoder().encode(d.bundle.ik_ed25519 + d.bundle.ik_mldsa65);
    const h = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
    return [...h].map((x) => x.toString(16).padStart(2, "0")).join("").toUpperCase();
  }
  return "";
}

export function hasDevice(store: KeyValueStore, userId: string): { mode: string; device_id: string } | null {
  const b = loadBlob(store, userId);
  return b ? { mode: b.mode, device_id: b.device_id } : null;
}
