/** In-memory mock of the Agora API + Mastodon timeline. State resets on page reload (or resetMock()). */
import { makeFixtures, type Fixtures } from "./fixtures";
import type { Group } from "../groups";
import { genericMock, resetGeneric } from "./generic";
import { notifyprefsMock, resetNotifyprefs } from "./notifyprefs";
import { privacyMock, resetPrivacy } from "./privacy";
import { resetVault, vaultMock } from "./vault";
import { resetVaultBackup, vaultBackupMock } from "./vaultbackup";
import { escrowMock, resetEscrow } from "./escrow";
import { resetWave3, wave3Mock } from "./wave3";
import { feedlinkMock, resetFeedlink } from "./feedlink";
import { businessMock, resetBusiness } from "./business";
import { resetSurveys, surveysMock } from "./surveys";
import { resetSecuremsg, securemsgMock } from "./securemsg";
import { reputationMock, resetReputation } from "./reputation";
import { searchMock } from "./search";
import { resetSecurity, securityMock } from "./security";
import { resetSupport, supportMock } from "./support";
import { resetSafety, safetyMock } from "./safety";

let db: Fixtures = makeFixtures();
let savedMock: Fixtures["suggestions"] = [];
export function resetMock(): void {
  db = makeFixtures();
  savedMock = [];
  resetGeneric();
  resetNotifyprefs();
  resetPrivacy();
  resetVault();
  resetVaultBackup();
  resetEscrow();
  resetWave3();
  resetFeedlink();
  resetBusiness();
  resetSurveys();
  resetSecuremsg();
  resetReputation();
  resetSecurity();
  resetSupport();
  resetSafety();
}
export function mockDb(): Fixtures {
  return db;
}

class MockError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

type Handler = (m: string[], body: unknown, query: Record<string, unknown>) => unknown;
const me = () => db.me.user_id;
const onboardingState = () => ({ steps: [], next_step: db.onboarded ? null : "basics", completed: db.onboarded, completeness: 0.8 });

const routes: [string, RegExp, Handler][] = [
  ["GET", /^\/account\/me$/, () => db.me],
  ["POST", /^\/account\/confirm-age$/, (_m, body) => {
    const b = (body as { birth_date?: string }).birth_date;
    const d = b ? new Date(`${b}T00:00:00Z`) : null;
    if (!d || Number.isNaN(d.getTime()) || d > new Date()) throw new MockError(400, "enter a real date of birth");
    const now = new Date();
    const age = now.getUTCFullYear() - d.getUTCFullYear()
      - (now.getUTCMonth() * 100 + now.getUTCDate() < d.getUTCMonth() * 100 + d.getUTCDate() ? 1 : 0);
    if (age < 13) throw new MockError(403, "We can't create an Agora account for you right now.");
    db.me = { ...db.me, age_checked: true, adult_confirmed: age >= 18 };
    return { age_checked: true, adult_confirmed: age >= 18 };
  }],
  ["POST", /^\/account\/export$/, () => ({ user: db.me, profile: db.profiles[me()], requests: db.requests, exported_at: new Date().toISOString() })],
  ["GET", /^\/profile\/persona$/, () => notFound()],
  ["PUT", /^\/profile\/persona$/, (_m, body) => ({ ...(body as object), enabled: true })],
  ["GET", /^\/profile\/me$/, () => ({ ...db.profiles[me()], onboarding: onboardingState() })],
  ["PATCH", /^\/profile\/me$/, (_m, body) => ({ ...updateMe(body), onboarding: onboardingState() })],
  ["GET", /^\/profile\/onboarding$/, () => onboardingState()],
  ["PUT", /^\/profile\/onboarding$/, (_m, body) => {
    updateMe((body as { data?: object }).data ?? {});
    return onboardingState();
  }],
  ["GET", /^\/profile\/taxonomy$/, (_m, _b, q) => ({ kind: q.kind, items: ["Ecology", "Mathematics", "Cell biology", "Physics"] })],
  ["GET", /^\/profile\/([^/]+)$/, ([id]) => {
    if (db.blocks.includes(id!)) notFound();
    return db.profiles[id!] ?? notFound();
  }],
  // meet: known kinds, any ref but "nope" (stands for a call the member may not join: same 404 as the API)
  ["GET", /^\/meet\/([^/]+)\/([^/]+)$/, ([kind, ref]) => {
    if (!["interview", "skillswap", "readinggroup", "journalclub"].includes(kind!) || ref === "nope") notFound();
    return { url: `/home?meet=${encodeURIComponent(kind!)}`, room: `agora-mock-${kind}`, signed: false, expires_in_s: 1200, moderator: false, kind };
  }],
  ["GET", /^\/integrations$/, () => ({ sources: ["openalex", "orcid"], connections: [] })],
  ["POST", /^\/integrations\/([^/]+)\/connect$/, ([source]) => ({ source, status: "connected" })],
  ["POST", /^\/integrations\/([^/]+)\/sync$/, ([source]) => ({ source, count: source === "orcid" ? (db.works[me()]?.length ?? 0) : 0 })],
  ["GET", /^\/integrations\/works$/, () => db.works[me()] ?? []],
  ["GET", /^\/matching\/suggestions$/, () => ({ items: db.suggestions.filter((s) => !db.blocks.includes(s.user_id)) })],
  ["GET", /^\/matching\/saved$/, () => ({ items: savedMock })],
  ["POST", /^\/matching\/suggestions\/([^/]+)\/(save|skip)$/, ([id, kind]) => {
    const s = db.suggestions.find((x) => x.user_id === id);
    if (s && kind === "save") savedMock = [s, ...savedMock];
    db.suggestions = db.suggestions.filter((s) => s.user_id !== id);
    return { ok: true };
  }],
  ["GET", /^\/matching\/collision\/current$/, () => (db.collision.opted_in ? db.collision : { opted_in: false, collision: null })],
  ["POST", /^\/matching\/collision\/(opt-in|opt-out)$/, ([which]) => {
    db.collision = { ...db.collision, opted_in: which === "opt-in" };
    return { opted_in: db.collision.opted_in };
  }],
  ["GET", /^\/requests\/(incoming|outgoing)$/, ([box], _b, q) => q.folder === "filtered" ? (safetyMock("GET", "/requests/incoming", null, me(), q) as { out: unknown }).out :
    db.requests.filter((r) => (box === "outgoing" ? r.from_user_id === me() : r.to_user_id === me()))],
  ["POST", /^\/requests$/, (_m, body) => {
    const b = body as { to_user_id: string; note: string };
    if (db.blocks.includes(b.to_user_id)) throw new MockError(403, "blocked");
    const r = { id: `r${db.requests.length + 1}`, from_user_id: me(), to_user_id: b.to_user_id, note: b.note,
      proposed_time: null, status: "pending", created_at: new Date().toISOString() };
    db.requests = [...db.requests, r];
    return r;
  }],
  ["GET", /^\/requests\/connections$/, (_m, _b, q) => (q.detail ? db.connections.map((id) => ({
    user_id: id, display_name: db.profiles[id]?.display_name ?? id, conversation_id: "dm:12,31,99" })) : db.connections)],
  ["POST", /^\/requests\/([^/]+)\/(accept|decline|withdraw)$/, ([id, action]) => {
    const r = db.requests.find((x) => x.id === id) ?? notFound();
    r.status = action === "accept" ? "accepted" : action === "decline" ? "declined" : "withdrawn";
    if (action === "accept") {
      return { request: r, interview: { id: "iv1", kind: "pair", conversation_id: "dm:12,31,99", jitsi_url: "https://meet.jit.si/agora-demo", status: "open" } };
    }
    return r;
  }],
  ["POST", /^\/moderation\/blocks\/([^/]+)$/, ([id]) => {
    db.blocks = [...db.blocks, id!];
    return { blocked_id: id, created_at: new Date().toISOString() };
  }],
  ["DELETE", /^\/moderation\/blocks\/([^/]+)$/, ([id]) => {
    db.blocks = db.blocks.filter((b) => b !== id);
    return { removed: true };
  }],
  ["GET", /^\/moderation\/blocks$/, () => db.blocks.map((b) => ({ blocked_id: b, created_at: new Date().toISOString() }))],
  ["GET", /^\/moderation\/policy$/, () => ({ minimum_age: 13, summary: ["Agora is for people doing research and study together."], contact_email: "safety@agora.example" })],
  ["POST", /^\/moderation\/reports$/, (_m, body) => ({ id: "rep_new", status: "open", created_at: new Date().toISOString(), resolution: null, ...(body as object) })],
  ["GET", /^\/moderation\/queue$/, () => db.reports.filter((r) => r.status === "open")],
  ["POST", /^\/moderation\/queue\/([^/]+)\/resolve$/, ([id], body) => {
    const r = db.reports.find((x) => x.id === id) ?? notFound();
    r.status = "resolved";
    r.resolution = (body as { action: string }).action;
    return r;
  }],
  ["GET", /^\/feed\/home$/, () => ({ items: db.timeline.filter((s) => !s.author || !db.blocks.includes(s.author.user_id)), feed_linked: true })],
  ["POST", /^\/feed\/posts\/([^/]+)\/discuss$/, () => ({ group_id: "g_bayes" })],
  ["POST", /^\/feed\/posts$/, (_m, body) => {
    const text = (body as { text: string }).text;
    const id = `s_new${db.timeline.length + 1}`;
    db.timeline = [{ id, account_id: `m_${me()}`, text, created_at: new Date().toISOString(), replies: 0, reblogs: 0,
      favourites: 0, url: null, author: { user_id: me(), display_name: db.profiles[me()]?.display_name ?? me() } }, ...db.timeline];
    return { status_id: id };
  }],
  ["GET", /^\/requests\/interviews$/, () => (db.requests.some((r) => r.status === "accepted")
    ? [{ id: "iv1", kind: "pair", conversation_id: "dm:12,31,99", jitsi_url: "/meet/interview/iv1", status: "open",
      other_display_name: "Ada Lovelace" }] : [])],
  ["POST", /^\/requests\/interviews\/([^/]+)\/rate$/, () => ({ ok: true })],
  ["GET", /^\/feed\/for-you$/, () => ({ items: db.forYou, feed_linked: true })],
  ["GET", /^\/feed\/suggestions$/, () => db.feedSuggestions],
  ["POST", /^\/feed\/follow\/([^/]+)$/, () => ({ following: true })],
  ["GET", /^\/timelines\/home$/, () => []],
  ["GET", /^\/notifications$/, (_m, _b, q) => {
    const items = q.unread_only ? db.notifications.filter((n) => !n.read) : db.notifications;
    return { items, unread_count: db.notifications.filter((n) => !n.read).length, next_before: null };
  }],
  ["GET", /^\/notifications\/unread-count$/, () => ({ unread_count: db.notifications.filter((n) => !n.read).length })],
  ["POST", /^\/notifications\/read-all$/, () => {
    db.notifications = db.notifications.map((n) => ({ ...n, read: true }));
    return { marked: 1, unread_count: 0 };
  }],
  ["POST", /^\/notifications\/([^/]+)\/read$/, ([id]) => {
    db.notifications = db.notifications.map((n) => (n.id === id ? { ...n, read: true } : n));
    return { ok: true };
  }],
  ["GET", /^\/notifications\/preferences$/, () => db.prefs],
  ["PUT", /^\/notifications\/preferences$/, (_m, body) => (db.prefs = { ...db.prefs, ...(body as object) })],
  ["GET", /^\/groups$/, () => db.groups],
  ["POST", /^\/groups$/, (_m, body) => {
    const b = body as { name: string; description?: string; ai_policy?: Group["ai_policy"]; member_ids?: string[]; confirm_post?: boolean };
    if (b.ai_policy === "post" && b.confirm_post !== true) throw new MockError(422, "allowing AI posting needs confirm_post=true (it is a separate opt-in)");
    const g: Group = { id: `g_${db.groups.length + 1}`, name: b.name, description: b.description ?? "", kind: "study",
      ai_policy: b.ai_policy ?? "humans_only", status: "open", member_count: 1 + (b.member_ids?.length ?? 0), max_members: 12,
      my_role: "admin", size_note: null, chat_channel_id: String(40 + db.groups.length) };
    db.groups = [...db.groups, g];
    return g;
  }],
  ["GET", /^\/groups\/invites\/mine$/, () => []],
  ["POST", /^\/groups\/invites\/([^/]+)\/(accept|decline)$/, ([, a]) => ({ status: a === "accept" ? "accepted" : "declined" })],
  ["POST", /^\/groups\/([^/]+)\/invites$/, () => ({ status: "pending" })],
  ["POST", /^\/groups\/([^/]+)\/join-requests$/, () => ({ status: "pending" })],
  ["GET", /^\/groups\/([^/]+)\/join-requests$/, () => []],
  ["POST", /^\/groups\/([^/]+)\/join-requests\/([^/]+)\/(approve|decline)$/, () => ({ status: "ok" })],
  ["GET", /^\/groups\/([^/]+)$/, ([id]) => db.groups.find((g) => g.id === id) ?? notFound()],
  ["GET", /^\/groups\/([^/]+)\/members$/, ([id]) => db.members[id!] ?? []],
  ["PUT", /^\/groups\/([^/]+)\/ai-policy$/, ([id], body) => {
    const g = db.groups.find((x) => x.id === id) ?? notFound();
    if (g.my_role !== "admin") throw new MockError(403, "group admins only");
    const b = body as { ai_policy: typeof g.ai_policy; confirm_post?: boolean };
    // Same rule as the API: posting is a separate opt-in.
    if (b.ai_policy === "post" && b.confirm_post !== true) throw new MockError(422, "allowing AI posting needs confirm_post=true (it is a separate opt-in)");
    g.ai_policy = b.ai_policy;
    return g;
  }],
  ["GET", /^\/bots\/groups\/([^/]+)$/, ([id]) => db.bots[id!] ?? []],
  ["GET", /^\/agents\/settings$/, () => db.ai],
  ["PUT", /^\/agents\/settings$/, (_m, body) => (db.ai = { ...db.ai, ...(body as object) })],
];

function notFound(): never {
  throw new MockError(404, "Not found");
}

function updateMe(body: unknown) {
  const id = db.me.user_id;
  const cur = db.profiles[id]!;
  const next = { ...cur, ...(body as object) };
  db.profiles[id] = next;
  if ((body as { display_name?: string }).display_name) db.me = { ...db.me, display_name: next.display_name };
  db.profiles[id] = next;
  return next;
}

export async function mockHandle<T>(method: string, path: string, body?: unknown, query?: Record<string, unknown>): Promise<T> {
  const { ApiError } = await import("../http");
  for (const [m, re, h] of routes) {
    if (m !== method) continue;
    const match = re.exec(path);
    if (!match) continue;
    try {
      const out = h(match.slice(1).map(decodeURIComponent), body, query ?? {});
      return structuredClone(out) as T;
    } catch (e) {
      if (e instanceof MockError) throw new ApiError(e.status, e.message);
      throw e;
    }
  }
  for (const special of [notifyprefsMock, privacyMock, vaultMock, vaultBackupMock, escrowMock, wave3Mock, feedlinkMock, businessMock, surveysMock, securemsgMock, reputationMock, supportMock, securityMock, safetyMock, searchMock]) {
    const r = special(method, path, body, me(), query ?? {});
    if (r.hit) {
      if (r.status) throw new ApiError(r.status, r.error ?? "Error");
      return structuredClone(r.out) as T;
    }
  }
  const g = genericMock(method, path, body, me());
  if (g.hit) return structuredClone(g.out) as T;
  throw new ApiError(404, `Mock: no route for ${method} ${path}`);
}
