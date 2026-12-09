/** In-memory mock of the vault routes. Stores what the client sends (ciphertext only), like the real server. */
import { fingerprint } from "@/lib/vault/fingerprint";

type Obj = Record<string, unknown>;
interface Key { pub: string; changed_at: string | null }
interface Hist { fingerprint: string; public_key: string; created_at: string; retired_at: string | null }
const WARN_MS = 72 * 3600_000;
let keys: Record<string, Key> = {};
let history: Record<string, Hist[]> = {};
let verified: Record<string, string> = {};
let entries: Obj[] = [];
let shares: Obj[] = [];
export function resetVault(): void {
  keys = {};
  history = {};
  verified = {};
  entries = [];
  shares = [];
}
const recent = (k: Key) => !!k.changed_at && Date.now() - Date.parse(k.changed_at) < WARN_MS;
const keyOut = (uid: string, k: Key) => ({ user_id: uid, public_key: k.pub, alg: "x25519-hkdf-sha256-aes256gcm", fingerprint: fingerprint(k.pub),
  changed_at: k.changed_at, recently_changed: recent(k) });
function fpOut(me: string, uid: string, k: Key): Obj {
  const fp = fingerprint(k.pub);
  const v = verified[`${me}|${uid}`] ?? null;
  return { ...keyOut(uid, k), verified_fingerprint: v, verified_at: v ? new Date().toISOString() : null,
    status: v === null ? "unverified" : v === fp ? "verified" : "changed" };
}
const id = (p: string) => `${p}_${Math.random().toString(36).slice(2, 10)}`;
const strip = (e: Obj) => {
  const { ciphertext: _c, nonce: _n, owner_wrapped_key: _w, owner_id: _o, ...rest } = e;
  void _c; void _n; void _w; void _o;
  return rest;
};

export function vaultMock(method: string, path: string, body: unknown, me: string): { hit: boolean; out?: unknown; status?: number; error?: string } {
  const b = (body ?? {}) as Obj;
  let m: RegExpExecArray | null;
  if (method === "PUT" && path === "/vault/keys/me") {
    const pub = String(b.public_key);
    const cur = keys[me];
    const now = new Date().toISOString();
    if (cur && cur.pub !== pub) {
      // like the server: replacing a key needs the old key's fingerprint (the mock skips the fresh sign-in check)
      if (String(b.expected_fingerprint ?? "") !== fingerprint(cur.pub)) return { hit: true, status: 409, error: "You already have a vault key. Confirm the fingerprint of the key you are replacing." };
      for (const h of history[me] ?? []) if (!h.retired_at) h.retired_at = now;
      for (const s of shares) if (s.recipient_id === me && !s.revoked_at) s.recipient_key_changed = true;
      keys[me] = { pub, changed_at: now };
      (history[me] ??= []).push({ fingerprint: fingerprint(pub), public_key: pub, created_at: now, retired_at: null });
      return { hit: true, out: { ...keyOut(me, keys[me]!), replaced: true } };
    }
    if (!cur) {
      keys[me] = { pub, changed_at: null };
      history[me] = [{ fingerprint: fingerprint(pub), public_key: pub, created_at: now, retired_at: null }];
    }
    return { hit: true, out: { ...keyOut(me, keys[me]!), replaced: false } };
  }
  if (method === "GET" && path === "/vault/keys/me/history") return { hit: true, out: history[me] ?? [] };
  if ((m = /^\/vault\/keys\/([^/]+)(\/fingerprint|\/safety-number|\/verify)?$/.exec(path))) {
    const uid = m[1]!;
    const k = keys[uid];
    const sub = m[2] ?? "";
    if (method === "DELETE" && sub === "/verify") { delete verified[`${me}|${uid}`]; return { hit: true, out: { verified: false } }; }
    if (!k) return { hit: true, status: 404, error: "no vault key" };
    if (method === "GET" && !sub) return { hit: true, out: keyOut(uid, k) };
    if (method === "GET" && sub === "/fingerprint") return { hit: true, out: fpOut(me, uid, k) };
    if (method === "POST" && sub === "/verify") {
      if (String(b.fingerprint) !== fingerprint(k.pub)) return { hit: true, status: 409, error: "that fingerprint is not this member's current key" };
      verified[`${me}|${uid}`] = String(b.fingerprint);
      return { hit: true, out: fpOut(me, uid, k) };
    }
    if (method === "GET" && sub === "/safety-number") return { hit: true, status: 404, error: "computed on the device in the mock" };
  }
  if (method === "POST" && path === "/vault/entries") {
    const e = { ...b, id: id("ve"), owner_id: me, seal_id: id("seal"), created_at: new Date().toISOString(), timestamp: new Date().toISOString() };
    entries.unshift(e);
    return { hit: true, out: strip(e) };
  }
  if (method === "GET" && path === "/vault/entries") return { hit: true, out: entries.filter((e) => e.owner_id === me).map(strip) };
  if ((m = /^\/vault\/entries\/([^/]+)(\/.*)?$/.exec(path))) {
    const e = entries.find((x) => x.id === m![1] && x.owner_id === me);
    if (!e) return { hit: true, status: 404, error: "entry not found" };
    const sub = m[2] ?? "";
    if (method === "GET" && !sub) return { hit: true, out: { ...e } };
    if (method === "DELETE" && !sub) {
      entries = entries.filter((x) => x !== e);
      shares = shares.filter((s) => s.entry_id !== e.id);
      return { hit: true, out: { deleted: true } };
    }
    if (method === "GET" && sub === "/proof") return { hit: true, out: { seal_id: e.seal_id, sha256: e.sha256, timestamp: e.timestamp, anchors: [], mock: true } };
    if (method === "GET" && sub === "/shares") return { hit: true, out: shares.filter((s) => s.entry_id === e.id) };
    if (method === "GET" && sub === "/access-log") return { hit: true, out: [] };
    if (method === "POST" && sub === "/shares") {
      const rk = keys[String(b.recipient_id)];
      if (rk && b.recipient_fingerprint && b.recipient_fingerprint !== fingerprint(rk.pub)) return { hit: true, status: 409, error: "the recipient's vault key changed after you loaded it" };
      if (rk && recent(rk) && !b.acknowledge_key_change) return { hit: true, status: 409, error: "the recipient's vault key changed recently; compare safety numbers, then confirm" };
      const hours = Number(b.expires_in_hours ?? 72);
      const s = { id: id("vs"), entry_id: e.id, owner_id: me, recipient_id: b.recipient_id, wrapped_key: b.wrapped_key,
        recipient_fingerprint: rk ? fingerprint(rk.pub) : null, recipient_key_changed: false,
        expires_at: new Date(Date.now() + hours * 3600_000).toISOString(), revoked_at: null, state: "active", view_only: true, watermark_id: id("wm") };
      shares.push(s);
      const { wrapped_key: _w, ...pub } = s;
      void _w;
      return { hit: true, out: pub };
    }
  }
  if (method === "POST" && (m = /^\/vault\/shares\/([^/]+)\/revoke$/.exec(path))) {
    const s = shares.find((x) => x.id === m![1] && x.owner_id === me);
    if (!s) return { hit: true, status: 404, error: "share not found" };
    Object.assign(s, { revoked_at: new Date().toISOString(), state: "revoked" });
    return { hit: true, out: s };
  }
  if (method === "GET" && path === "/vault/shared-with-me") return { hit: true, out: shares.filter((s) => s.recipient_id === me && s.state === "active") };
  if (method === "GET" && (m = /^\/vault\/shares\/([^/]+)\/content$/.exec(path))) {
    const s = shares.find((x) => x.id === m![1] && x.recipient_id === me);
    if (!s) return { hit: true, status: 404, error: "share not found" };
    if (s.state !== "active") return { hit: true, status: 410, error: `share is ${String(s.state)}` };
    const e = entries.find((x) => x.id === s.entry_id)!;
    return { hit: true, out: { share_id: s.id, entry_id: e.id, kind: e.kind, sha256: e.sha256, seal_id: e.seal_id, ciphertext: e.ciphertext, nonce: e.nonce,
      encrypted_meta: e.encrypted_meta ?? null, wrapped_key: s.wrapped_key, view_only: true, watermark_id: s.watermark_id, expires_at: s.expires_at,
      notice: "View-only, watermarked and expiring. Show the watermark id on every rendered page." } };
  }
  return { hit: false };
}
