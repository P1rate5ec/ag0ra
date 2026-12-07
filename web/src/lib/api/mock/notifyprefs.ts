/** Mock of the notification controls routes (services/agora/modules/notifications/router.py). Preferences
 * themselves live in the shared fixtures (router.ts serves GET/PUT /notifications/preferences). */
import { mockDb } from "./router";

type Res = { hit: false } | { hit: true; out: unknown; status?: number; error?: string };
const ok = (out: unknown): Res => ({ hit: true, out });
const err = (status: number, error: string): Res => ({ hit: true, out: null, status, error });
const HOURS: Record<string, number> = { "1h": 1, "8h": 8, "24h": 24 };

interface State { subscriptions: string[] }
let st: State = { subscriptions: [] };
export function resetNotifyprefs(): void {
  st = { subscriptions: [] };
}

export function notifyprefsMock(method: string, path: string, body: unknown, _me: string, query: Record<string, unknown> = {}): Res {
  void _me;
  const db = mockDb();
  const b = (body ?? {}) as Record<string, unknown>;
  if (method === "GET" && path === "/notifications/controls") {
    const p = db.prefs;
    const digest = Object.entries(p.kinds).filter(([, f]) => f.email_digest).map(([k]) => k).sort();
    return ok({ ...p, paused_until: p.paused_until ?? null, paused_indefinitely: !!p.paused_indefinitely,
      email_opt_out: !!p.email_opt_out, email_include_body: !!p.email_include_body,
      email: { address: db.me.email, digest_kinds: digest, digest_on: digest.length > 0 && !p.email_opt_out, opted_out: !!p.email_opt_out },
      webpush: { configured: true, subscriptions: st.subscriptions.length } });
  }
  if (path === "/notifications/pause") {
    if (method === "DELETE") {
      db.prefs = { ...db.prefs, paused_until: null, paused_indefinitely: false };
      return ok(db.prefs);
    }
    if (method === "POST") {
      const d = String(b.duration);
      if (d === "forever") db.prefs = { ...db.prefs, paused_until: null, paused_indefinitely: true };
      else if (HOURS[d]) db.prefs = { ...db.prefs, paused_until: new Date(Date.now() + HOURS[d]! * 3600_000).toISOString(), paused_indefinitely: false };
      else return err(400, "pause must be 1h, 8h, 24h, forever or off");
      return ok(db.prefs);
    }
  }
  if (method === "POST" && path === "/notifications/test") return ok({ devices: st.subscriptions.length, sent: st.subscriptions.length ? 1 : 0 });
  if (method === "GET" && path === "/notifications/webpush/public-key") return ok({ public_key: "BMockKeyForTests", configured: true });
  if (path === "/notifications/webpush/subscriptions") {
    if (method === "POST") {
      const ep = String(b.endpoint ?? "");
      if (!ep.startsWith("https://")) return err(400, "endpoint must be an https push service address");
      st.subscriptions = [...st.subscriptions.filter((e) => e !== ep), ep];
      return ok({ id: `wp_${st.subscriptions.length}`, platform: "web" });
    }
    if (method === "DELETE") {
      const ep = String(query.endpoint ?? "");
      const had = st.subscriptions.includes(ep);
      st.subscriptions = st.subscriptions.filter((e) => e !== ep);
      return ok({ removed: had });
    }
  }
  return { hit: false };
}
