/** Mock of the personal safety routes (moderation/safety_routes.py), my actions and appeals, and filtered requests. */
type Res = { hit: false } | { hit: true; out: unknown; status?: number; error?: string };
const ok = (out: unknown): Res => ({ hit: true, out });
const err = (status: number, error: string): Res => ({ hit: true, out: null, status, error });

interface P { user_id: string; display_name: string; created_at: string }
interface W { id: string; phrase: string; expires_at: string | null; created_at: string }
interface A { id: string; kind: string; reason: string; active: boolean; created_at: string; reason_category: string;
  content: { kind: string; target_id: string } | null; appeal: { id: string; status: string; decision_note: string } | null }

const NAMES: Record<string, string> = { u_lin: "Lin Haoran", u_sofia: "Sofia Reyes", u_kwame: "Kwame Mensah", u_ada: "Ada Okafor" };
const ago = (h: number) => new Date(Date.now() - h * 3_600_000).toISOString();
const DAYS: Record<string, number | null> = { "1d": 1, "7d": 7, "30d": 30, forever: null };
let n = 0;

interface State {
  mutes: P[]; restricts: P[]; words: W[]; prefs: { allow: string; outside: string; limited: boolean };
  actions: A[]; reports: unknown[]; filtered: unknown[];
}
const fresh = (): State => ({
  mutes: [], restricts: [], words: [{ id: "mw_1", phrase: "spoilers", expires_at: ago(-24 * 6), created_at: ago(24) }],
  prefs: { allow: "everyone", outside: "filter", limited: false },
  actions: [],
  reports: [{ id: "rep_mine_1", kind: "feed_status", target_id: "s9", reason: "spam", status: "resolved", outcome: "content_removed", created_at: ago(72) },
    { id: "rep_mine_2", kind: "user", target_id: "u_x", reason: "harassment", status: "in_review", outcome: null, created_at: ago(5) }],
  filtered: [{ id: "rf1", from_user_id: "u_kwame", to_user_id: "u_ada", note: "Quick question about your preprint", status: "pending",
    created_at: ago(8), folder: "filtered" }],
});
let s = fresh();
export function resetSafety(): void {
  s = fresh();
}
/** Tests: give the signed-in member an action against them (so the account status page lists it). */
export function setMockActions(actions: A[]): void {
  s.actions = actions;
}

const person = (uid: string): P => ({ user_id: uid, display_name: NAMES[uid] ?? uid, created_at: new Date().toISOString() });

export function safetyMock(method: string, path: string, body: unknown, _me: string, query: Record<string, unknown> = {}): Res {
  const b = (body ?? {}) as Record<string, unknown>;
  let m: RegExpExecArray | null;
  if (method === "GET" && path === "/requests/incoming" && query.folder === "filtered") return ok(s.filtered);
  for (const [key, list] of [["mutes", "mutes"], ["restricts", "restricts"]] as const) {
    if (method === "GET" && path === `/moderation/${key}`) return ok(s[list]);
    if ((m = new RegExp(`^/moderation/${key}/([^/]+)$`).exec(path))) {
      const uid = decodeURIComponent(m[1]!);
      if (method === "POST") {
        if (!s[list].some((p) => p.user_id === uid)) s[list] = [...s[list], person(uid)];
        return ok({ user_id: uid });
      }
      if (method === "DELETE") {
        const before = s[list].length;
        s[list] = s[list].filter((p) => p.user_id !== uid);
        return ok({ removed: s[list].length < before });
      }
    }
  }
  if (method === "GET" && path === "/moderation/muted-words") return ok(s.words);
  if (method === "POST" && path === "/moderation/muted-words") {
    const phrase = String(b.phrase ?? "").trim().toLowerCase().replace(/\s+/g, " ");
    if (!phrase) return err(400, "enter a word or phrase");
    const days = DAYS[String(b.duration ?? "forever")];
    if (days === undefined) return err(422, "duration must be one of 1d, 7d, 30d, forever");
    const w: W = { id: `mw_${++n + 1}`, phrase, expires_at: days ? new Date(Date.now() + days * 86_400_000).toISOString() : null,
      created_at: new Date().toISOString() };
    s.words = [...s.words.filter((x) => x.phrase !== phrase), w];
    return ok(w);
  }
  if (method === "DELETE" && (m = /^\/moderation\/muted-words\/([^/]+)$/.exec(path))) {
    const before = s.words.length;
    s.words = s.words.filter((w) => w.id !== m![1]);
    return ok({ removed: s.words.length < before });
  }
  if (method === "GET" && path === "/moderation/contact-prefs") return ok(s.prefs);
  if (method === "PUT" && path === "/moderation/contact-prefs") {
    s.prefs = { ...s.prefs, allow: String(b.allow), outside: String(b.outside ?? "filter") };
    return ok(s.prefs);
  }
  if (method === "GET" && path === "/moderation/reports/mine") return ok(s.reports);
  if (method === "GET" && path === "/moderation/me/actions") return ok(s.actions);
  if (method === "POST" && (m = /^\/moderation\/actions\/([^/]+)\/appeal$/.exec(path))) {
    const a = s.actions.find((x) => x.id === m![1]);
    if (!a) return err(404, "action not found");
    if (a.appeal) return err(409, "this action was already appealed");
    a.appeal = { id: `ap_${++n}`, status: "open", decision_note: "" };
    return ok({ id: a.appeal.id, action_id: a.id, status: "open" });
  }
  return { hit: false };
}
