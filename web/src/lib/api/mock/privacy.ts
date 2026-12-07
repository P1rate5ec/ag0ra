/** Mock of privacy toggles, deactivation and deletion grace (services/agora/modules/account/privacy_routes.py). */
import { mockDb } from "./router";

type Res = { hit: false } | { hit: true; out: unknown; status?: number; error?: string };
const ok = (out: unknown): Res => ({ hit: true, out });
const err = (status: number, error: string): Res => ({ hit: true, out: null, status, error });
const DEFAULTS = { discoverable_by_email: false, search_engine_indexing: false, show_online_status: true, read_receipts: true };

let prefs = { ...DEFAULTS };
let prior = "active";
export function resetPrivacy(): void {
  prefs = { ...DEFAULTS };
  prior = "active";
}

function lifecycle() {
  const me = mockDb().me;
  return { status: me.status, deactivated_at: me.deactivated_at ?? null, deletion_scheduled_at: me.deletion_scheduled_at ?? null };
}

function deactivate(): void {
  const db = mockDb();
  if (db.me.status === "deactivated") return;
  prior = db.me.status;
  db.me = { ...db.me, status: "deactivated", deactivated_at: new Date().toISOString() };
}

function reactivate(): Res {
  const db = mockDb();
  if (db.me.status !== "deactivated") return err(400, "this account is not deactivated");
  db.me = { ...db.me, status: prior, deactivated_at: null, deletion_scheduled_at: null };
  return ok(lifecycle());
}

export function privacyMock(method: string, path: string, body: unknown, _me: string, query: Record<string, unknown> = {}): Res {
  void _me;
  const db = mockDb();
  if (path === "/account/privacy") {
    if (method === "GET") return ok(prefs);
    if (method === "PUT") {
      for (const [k, v] of Object.entries((body ?? {}) as Record<string, unknown>)) {
        if (k in prefs && typeof v === "boolean") prefs = { ...prefs, [k]: v };
      }
      return ok({ ...prefs, chat_applied: false });
    }
  }
  if (method === "POST" && path === "/account/deactivate") {
    deactivate();
    return ok(lifecycle());
  }
  if (method === "POST" && path === "/account/reactivate") return reactivate();
  if (method === "POST" && path === "/account/me/cancel-deletion") {
    if (!db.me.deletion_scheduled_at) return err(400, "no deletion is scheduled");
    return reactivate();
  }
  if (method === "DELETE" && path === "/account/me") {
    const now = query.now === true || query.now === "true";
    if (now) {
      db.me = { ...db.me, status: "deleted" };
      return ok({ deleted: true, scheduled: false });
    }
    deactivate();
    const at = mockDb().me.deletion_scheduled_at ?? new Date(Date.now() + 30 * 86400_000).toISOString();
    mockDb().me = { ...mockDb().me, deletion_scheduled_at: at };
    return ok({ deleted: false, scheduled: true, ...lifecycle() });
  }
  return { hit: false };
}
