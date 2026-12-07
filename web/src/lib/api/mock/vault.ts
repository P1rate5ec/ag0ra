/** In-memory mock of the vault routes. Stores what the client sends (ciphertext only), like the real server. */
type Obj = Record<string, unknown>;
let keys: Record<string, string> = {};
let entries: Obj[] = [];
let shares: Obj[] = [];
export function resetVault(): void {
  keys = {};
  entries = [];
  shares = [];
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
    keys[me] = String(b.public_key);
    return { hit: true, out: { user_id: me, public_key: keys[me], alg: "x25519" } };
  }
  if (method === "GET" && (m = /^\/vault\/keys\/([^/]+)$/.exec(path))) {
    const k = keys[m[1]!];
    return k ? { hit: true, out: { user_id: m[1], public_key: k, alg: "x25519" } } : { hit: true, status: 404, error: "no key" };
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
      const hours = Number(b.expires_in_hours ?? 72);
      const s = { id: id("vs"), entry_id: e.id, owner_id: me, recipient_id: b.recipient_id, wrapped_key: b.wrapped_key,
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
