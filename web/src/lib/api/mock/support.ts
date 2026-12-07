/** Mock of services/agora/modules/support/router.py and the API's /healthz, /readyz. */
type Obj = Record<string, unknown>;
type Res = { hit: false } | { hit: true; out: unknown; status?: number; error?: string };
const ok = (out: unknown): Res => ({ hit: true, out });
const err = (status: number, error: string): Res => ({ hit: true, out: null, status, error });

interface Msg { id: string; from_staff: boolean; body: string; created_at: string; author_id: string | null }
interface T { id: string; user_id: string | null; category: string; privacy_kind: string | null; subject: string; status: string;
  created_at: string; last_activity_at: string; due_by: string | null; source: string; contact_email: string | null; messages: Msg[] }

const ago = (h: number) => new Date(Date.now() - h * 3_600_000).toISOString();
let n = 0;
const nid = (p: string) => `${p}_${++n}`;
const fresh = (): T[] => [
  { id: "st_1", user_id: "u_ada", category: "bug", privacy_kind: null, subject: "Notifications arrive twice", status: "waiting",
    created_at: ago(50), last_activity_at: ago(20), due_by: null, source: "member", contact_email: null,
    messages: [
      { id: "sm_1", from_staff: false, body: "Every connect request shows up twice in my notifications.", created_at: ago(50), author_id: "u_ada" },
      { id: "sm_2", from_staff: true, body: "Thanks for telling us. Does it still happen after reloading the page?", created_at: ago(20), author_id: "u_staff" },
    ] },
  { id: "st_2", user_id: "u_lin", category: "privacy", privacy_kind: "access", subject: "Copy of my data", status: "open",
    created_at: ago(5), last_activity_at: ago(5), due_by: new Date(Date.now() + 29 * 86_400_000).toISOString(), source: "member",
    contact_email: null, messages: [{ id: "sm_3", from_staff: false, body: "Please send me everything you hold about me.", created_at: ago(5), author_id: "u_lin" }] },
];
let tickets = fresh();
let health = { live: true, database: "ok", modules: "ok" };
export function resetSupport(): void {
  tickets = fresh();
  health = { live: true, database: "ok", modules: "ok" };
}
/** Tests: simulate an outage on the status page. */
export function setMockHealth(h: Partial<typeof health>): void {
  health = { ...health, ...h };
}

const view = (t: T, staff: boolean, withMessages: boolean): Obj => {
  const out: Obj = { id: t.id, category: t.category, privacy_kind: t.privacy_kind, subject: t.subject, status: t.status,
    created_at: t.created_at, last_activity_at: t.last_activity_at, due_by: t.due_by };
  if (staff) Object.assign(out, { user_id: t.user_id, source: t.source, contact_email: t.contact_email });
  if (withMessages) out.messages = t.messages.map((m) => (staff ? m : { id: m.id, from_staff: m.from_staff, body: m.body, created_at: m.created_at }));
  return out;
};
const len = (s: unknown, min: number, max: number) => typeof s === "string" && s.trim().length >= min && s.trim().length <= max;

export function supportMock(method: string, path: string, body: unknown, me: string, query: Record<string, unknown> = {}): Res {
  if (method === "GET" && path === "/healthz") return health.live ? ok({ status: "ok" }) : err(503, "Agora had a problem on its side.");
  if (method === "GET" && path === "/readyz") {
    if (!health.live) return err(503, "Agora had a problem on its side.");
    const ready = health.database === "ok" && health.modules === "ok";
    const out = { ready, checks: { database: health.database, modules: health.modules } };
    return ready ? ok(out) : { hit: true, out: null, status: 503, error: JSON.stringify(out) };
  }
  if (!path.startsWith("/support/")) return { hit: false };
  const b = (body ?? {}) as Obj;
  const now = new Date().toISOString();
  const find = (id: string | undefined, staff: boolean) => tickets.find((t) => t.id === id && (staff || t.user_id === me));
  if (method === "GET" && path === "/support/categories") {
    return ok({ categories: ["account", "security", "safety", "billing", "bug", "feature", "privacy", "other"],
      privacy_kinds: ["access", "correct", "delete", "withdraw_consent"], signed_out_categories: ["account"] });
  }
  if (method === "POST" && (path === "/support/tickets" || path === "/support/contact")) {
    if (!len(b.subject, 3, 200)) return err(422, "Subject: enter 3 to 200 characters");
    if (!len(b.body, 10, 5000)) return err(422, "Body: tell us a little more (at least 10 characters)");
    const signedOut = path === "/support/contact";
    if (signedOut && b.category !== "account") return err(401, "Sign in to contact us about this.");
    if (signedOut && !/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(String(b.email ?? ""))) return err(422, "Email: enter an email address we can reply to");
    if (b.category === "privacy" && !b.privacy_kind) return err(422, "privacy_kind is required for privacy requests");
    const mine = tickets.filter((t) => t.user_id === me && Date.now() - Date.parse(t.created_at) < 86_400_000);
    if (!signedOut && mine.length >= 5) return err(429, "You've opened several requests today. Add to an open one, or try again tomorrow.");
    const t: T = { id: nid("st"), user_id: signedOut ? null : me, category: String(b.category), subject: String(b.subject).trim(),
      privacy_kind: b.category === "privacy" ? String(b.privacy_kind) : null, status: "open", created_at: now, last_activity_at: now,
      due_by: b.category === "privacy" ? new Date(Date.now() + 30 * 86_400_000).toISOString() : null,
      source: signedOut ? "signed_out" : "member", contact_email: signedOut ? String(b.email).toLowerCase() : null,
      messages: [{ id: nid("sm"), from_staff: false, body: String(b.body).trim(), created_at: now, author_id: signedOut ? null : me }] };
    tickets.unshift(t);
    return signedOut ? ok({ id: t.id, status: "open", received: true }) : ok(view(t, false, true));
  }
  if (method === "GET" && path === "/support/tickets") return ok({ items: tickets.filter((t) => t.user_id === me).map((t) => view(t, false, false)) });
  if (method === "GET" && path === "/support/queue") {
    const st = query.status as string | undefined;
    const cat = query.category as string | undefined;
    return ok({ items: tickets.filter((t) => (!st || t.status === st) && (!cat || t.category === cat))
      .sort((a, z) => (a.due_by ? 0 : 1) - (z.due_by ? 0 : 1) || a.last_activity_at.localeCompare(z.last_activity_at))
      .map((t) => view(t, true, false)) });
  }
  const m = /^\/support\/(tickets|queue)\/([^/]+)(?:\/(reply|close|status))?$/.exec(path);
  if (!m) return err(404, "Not found");
  const staff = m[1] === "queue";
  const t = find(m[2], staff);
  if (!t) return err(404, "Not found");
  if (method === "GET" && !m[3]) return ok(view(t, staff, true));
  if (method === "POST" && m[3] === "reply") {
    if (!len(b.body, 1, 5000)) return err(422, "Write a reply first");
    t.messages.push({ id: nid("sm"), from_staff: staff, body: String(b.body).trim(), created_at: now, author_id: me });
    t.status = staff ? String(b.status ?? "waiting") : "open";
    t.last_activity_at = now;
    return ok(view(t, staff, true));
  }
  if (method === "POST" && m[3] === "close" && !staff) { t.status = "closed"; t.last_activity_at = now; return ok(view(t, false, false)); }
  if (method === "POST" && m[3] === "status" && staff) { t.status = String(b.status); t.last_activity_at = now; return ok(view(t, true, false)); }
  return err(404, "Not found");
}
