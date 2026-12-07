/** In-memory mock of the vault key recovery routes. Stores only what the client sends, like the real server. */
type Obj = Record<string, unknown>;
type Out = { hit: boolean; out?: unknown; status?: number; error?: string };
const DAY = 86_400_000;
let backups: Record<string, Obj> = {};
let sets: Record<string, { threshold: number; key_check: string; shares: { contact_id: string; envelope: unknown }[] }> = {};
let reqs: Obj[] = [];
let responses: { request_id: string; contact_id: string; decision: string; envelope: unknown }[] = [];
export function resetVaultBackup(): void {
  backups = {};
  sets = {};
  reqs = [];
  responses = [];
}
/** Tests/demo only: end the 24-hour waiting period of every open request. */
export function mockEndRecoveryWait(): void {
  for (const r of reqs) r.release_at = new Date(Date.now() - 1000).toISOString();
}
const id = () => `vrr_${Math.random().toString(36).slice(2, 10)}`;
const ok = (out: unknown): Out => ({ hit: true, out });
const err = (status: number, error: string): Out => ({ hit: true, status, error });
const isOpen = (r: Obj) => r.status === "open" && Date.parse(String(r.expires_at)) > Date.now();
const released = (r: Obj) => isOpen(r) && Date.parse(String(r.release_at)) <= Date.now();

function view(r: Obj): Obj {
  if (r.status === "open" && !isOpen(r)) r.status = "expired";
  const set = sets[String(r.owner_id)];
  const rs = responses.filter((x) => x.request_id === r.id);
  const approved = rs.filter((x) => x.decision === "approved");
  return { ...r, approvals: approved.length, released: released(r), shares: released(r) ? approved.map((x) => x.envelope) : [],
    contacts: (set?.shares ?? []).map((s) => ({ contact_id: s.contact_id, display_name: s.contact_id,
      state: rs.find((x) => x.contact_id === s.contact_id)?.decision ?? "pending" })) };
}

export function vaultBackupMock(method: string, path: string, body: unknown, me: string): Out {
  const b = (body ?? {}) as Obj;
  let m: RegExpExecArray | null;
  if (path === "/vault/keys/me/backup") {
    if (method === "PUT") {
      const now = new Date().toISOString();
      if (backups[me] && backups[me].key_check !== b.key_check) delete sets[me];
      backups[me] = { version: 1, ciphertext: b.ciphertext, nonce: b.nonce, key_check: b.key_check, created_at: backups[me]?.created_at ?? now, updated_at: now };
      return ok(backups[me]);
    }
    if (method === "GET") return backups[me] ? ok(backups[me]) : err(404, "no backup");
    if (method === "DELETE") { const had = !!backups[me]; delete backups[me]; delete sets[me]; return ok({ deleted: had }); }
  }
  if (path === "/vault/recovery/contacts") {
    if (method === "PUT") {
      if (!backups[me]) return err(409, "set up a recovery key backup first");
      const shares = (b.shares ?? []) as { contact_id: string; envelope: unknown }[];
      const t = Number(b.threshold);
      if (shares.length < 3 || shares.length > 5 || t < 2 || t > shares.length) return err(422, "choose 3 to 5 contacts and a valid threshold");
      sets[me] = { threshold: t, key_check: String(backups[me].key_check), shares };
    }
    if (method === "DELETE") { delete sets[me]; return ok({ deleted: true }); }
    const s = sets[me];
    return ok({ threshold: s?.threshold ?? null, matches_backup: !!s && s.key_check === backups[me]?.key_check, updated_at: s ? new Date().toISOString() : null,
      contacts: (s?.shares ?? []).map((x) => ({ contact_id: x.contact_id, display_name: x.contact_id })) });
  }
  if (method === "GET" && path === "/vault/recovery/held") {
    return ok(Object.entries(sets).filter(([, s]) => s.shares.some((x) => x.contact_id === me))
      .map(([owner, s]) => ({ owner_id: owner, display_name: owner, threshold: s.threshold, since: new Date().toISOString() })));
  }
  if (method === "POST" && path === "/vault/recovery/requests") {
    if (!sets[me]) return err(409, "you have no trusted contacts set up");
    if (reqs.some((r) => r.owner_id === me && isOpen(r))) return err(409, "you already have an open recovery request");
    const now = Date.now();
    const r: Obj = { id: id(), owner_id: me, status: "open", threshold: sets[me].threshold, temp_public_key: b.temp_public_key,
      created_at: new Date(now).toISOString(), release_at: new Date(now + DAY).toISOString(), expires_at: new Date(now + 7 * DAY).toISOString() };
    reqs.push(r);
    return ok(view(r));
  }
  if (method === "GET" && path === "/vault/recovery/requests/mine") {
    const mine = reqs.filter((r) => r.owner_id === me);
    return ok(mine.length ? view(mine[mine.length - 1]!) : null);
  }
  if (method === "GET" && path === "/vault/recovery/requests/incoming") {
    return ok(reqs.filter((r) => isOpen(r) && !responses.some((x) => x.request_id === r.id && x.contact_id === me)).flatMap((r) => {
      const share = sets[String(r.owner_id)]?.shares.find((s) => s.contact_id === me);
      return share ? [{ id: r.id, owner_id: r.owner_id, display_name: r.owner_id, created_at: r.created_at, expires_at: r.expires_at,
        temp_public_key: r.temp_public_key, my_envelope: share.envelope }] : [];
    }));
  }
  if ((m = /^\/vault\/recovery\/requests\/([^/]+)(\/[a-z]+)?$/.exec(path))) {
    const r = reqs.find((x) => x.id === m![1]);
    if (!r) return err(404, "recovery request not found");
    const sub = m[2] ?? "";
    if (sub === "/approve" || sub === "/decline") {
      if (!sets[String(r.owner_id)]?.shares.some((s) => s.contact_id === me)) return err(404, "recovery request not found");
      if (!isOpen(r)) return err(409, `request is ${String(r.status)}`);
      if (responses.some((x) => x.request_id === r.id && x.contact_id === me)) return err(409, "you already answered this request");
      const decision = sub === "/approve" ? "approved" : "declined";
      responses.push({ request_id: String(r.id), contact_id: me, decision, envelope: decision === "approved" ? b.envelope : null });
      return ok({ request_id: r.id, decision });
    }
    if (r.owner_id !== me) return err(404, "recovery request not found");
    if (method === "GET" && !sub) return ok(view(r));
    if (sub === "/cancel") { if (!isOpen(r)) return err(409, "request is closed"); r.status = "cancelled"; return ok(view(r)); }
    if (sub === "/complete") { if (!released(r)) return err(409, "shares are not released yet"); r.status = "completed"; return ok(view(r)); }
  }
  return { hit: false };
}
