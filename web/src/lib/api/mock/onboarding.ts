/** Mock of the chapter onboarding (services/agora/modules/profile/onboarding.py) and of a brand-new member, so the
 * mock-mode browser walk (web/e2e/journey.mock.mjs) can go sign-up -> onboarding -> discover -> request ->
 * connection -> group/feed/chat without an API.
 *
 * New-member scenario: open any page with `?mock=new` once (kept for the tab in sessionStorage). In that scenario the
 * mock world is also saved to sessionStorage after every write, so a reload resumes the onboarding the way the real
 * server-saved progress does. The default scenario (the fixture member Ada) is unchanged and resets on reload. */
import type { Fixtures } from "./fixtures";
import type { Profile } from "../profile";

export const SCENARIO_KEY = "agora.mock.scenario";
const STATE_KEY = "agora.mock.state";
const CHAPTER_FIELDS: Record<string, string[]> = {
  you: ["display_name", "bio", "fields", "methods", "topics", "career_stage"],
  intent: ["goals", "open_questions", "availability"],
  connect: ["visibility", "agent_shareable", "links"],
};
const ORDER = ["you", "intent", "connect"] as const;

export interface MockOnboarding {
  chapters: Record<string, { saved_at: string; skipped: boolean }>;
  current_chapter: string | null;
  finished: boolean;
  deferred: boolean;
}

export function freshOnboarding(done: boolean): MockOnboarding {
  return { chapters: {}, current_chapter: null, finished: done, deferred: false };
}

function storage(): Storage | null {
  return typeof window === "undefined" ? null : window.sessionStorage;
}

/** `?mock=new` on any URL switches this tab to the new-member scenario. */
export function newMemberScenario(): boolean {
  const s = storage();
  if (!s) return false;
  if (new URLSearchParams(window.location.search).get("mock") === "new" && s.getItem(SCENARIO_KEY) !== "new") {
    s.setItem(SCENARIO_KEY, "new");
    s.removeItem(STATE_KEY);
  }
  return s.getItem(SCENARIO_KEY) === "new";
}

export function loadSaved<T>(): T | null {
  const raw = storage()?.getItem(STATE_KEY);
  try {
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

export function persist(world: unknown): void {
  if (newMemberScenario()) storage()?.setItem(STATE_KEY, JSON.stringify(world));
}

/** A member who just signed up: age not checked yet, onboarding not started, signed in with ORCID. */
export function asNewMember(f: Fixtures): Fixtures {
  const id = "u_new";
  const profile: Profile = {
    user_id: id, display_name: "Noor Haddad", bio: "", fields: [], methods: [], topics: [], career_stage: null, goals: [],
    languages: [], timezone: null, open_questions: [], availability: null, links: {}, visibility: {},
  };
  return {
    ...f,
    me: { ...f.me, user_id: id, display_name: "Noor Haddad", email: "noor@example.org", orcid: "0000-0003-4444-5555",
      age_checked: false, adult_confirmed: false, zulip_user_id: "77", mastodon_account_id: "m_u_new" },
    profiles: { ...f.profiles, [id]: profile },
    works: { ...f.works, [id]: [{ title: "Diffusion limits of plankton patchiness", doi: "10.5555/agora.0301", year: 2024,
      topics: [{ name: "Patchiness", field: "Ecology" }] }] },
    requests: [{ id: "r1", from_user_id: "u_sofia", to_user_id: id, note: "Your bloom models could help my count data. Chat?",
      proposed_time: null, status: "pending", created_at: new Date(Date.UTC(2026, 11, 5, 9)).toISOString() }],
    connections: [],
    groups: [],
    members: {},
    timeline: f.timeline.filter((s) => s.author?.user_id !== "u_ada"),
    onboarded: false,
    onboarding: freshOnboarding(false),
  };
}

type World = Fixtures;

export function onboardingState(db: World) {
  const ob = db.onboarding;
  const p = db.profiles[db.me.user_id];
  const chapters = ORDER.map((c) => ({ chapter: c, fields: CHAPTER_FIELDS[c], saved: Boolean(ob.chapters[c]),
    skipped: Boolean(ob.chapters[c]?.skipped), saved_at: ob.chapters[c]?.saved_at ?? null }));
  const completed = db.onboarded || ob.finished;
  return {
    steps: [], next_step: completed ? null : "basics", completed, completeness: 0.5,
    chapters, resume_chapter: ob.finished ? null : (chapters.find((c) => !c.saved)?.chapter ?? null),
    current_chapter: ob.current_chapter, finished: ob.finished, deferred: ob.deferred && !ob.finished,
    minimum_met: Boolean(p?.display_name && (p.fields.length || p.topics.length)),
    needs_onboarding: !(completed || ob.deferred),
  };
}

export function saveChapter(db: World, chapter: string, body: { data?: Record<string, unknown>; skip?: boolean },
  update: (b: object) => void): ReturnType<typeof onboardingState> {
  const allowed = CHAPTER_FIELDS[chapter];
  if (!allowed) throw Object.assign(new Error("unknown chapter"), { status: 400 });
  const data = body.skip ? {} : Object.fromEntries(Object.entries(body.data ?? {}).filter(([, v]) => v !== null && v !== undefined));
  const extra = Object.keys(data).filter((k) => !allowed.includes(k));
  if (extra.length) throw Object.assign(new Error(`fields not part of chapter ${chapter}: ${extra.join(", ")}`), { status: 400 });
  if ("visibility" in data) {
    const cur = db.profiles[db.me.user_id]!.visibility;
    data.visibility = { ...cur, ...(data.visibility as object) };
  }
  update(data);
  db.onboarding = { ...db.onboarding, chapters: { ...db.onboarding.chapters, [chapter]: { saved_at: new Date().toISOString(), skipped: Boolean(body.skip) } },
    current_chapter: chapter };
  return onboardingState(db);
}

const LEVEL_DEFAULT: Record<string, string> = { display_name: "public", languages: "public", timezone: "public" };

/** Same rule as profile.service.filtered: public for everyone, followers for followers and connections, matches for
 * connections only. */
export function preview(db: World, visibility?: Record<string, string>) {
  const p = db.profiles[db.me.user_id]!;
  const levels = { ...(p.visibility as Record<string, string>), ...(visibility ?? {}) };
  const view = (follows: boolean, connected: boolean) => {
    const out: Record<string, unknown> = { user_id: p.user_id };
    for (const [k, v] of Object.entries(p)) {
      if (k === "user_id" || k === "visibility" || k === "mastodon_acct" || k === "agent_shareable") continue;
      const lvl = levels[k] ?? LEVEL_DEFAULT[k] ?? "matches";
      if (lvl === "public" || (lvl === "followers" && (follows || connected)) || (lvl === "matches" && connected)) out[k] = v;
    }
    if (!out.display_name) out.display_name = db.me.display_name;
    return out;
  };
  const member = view(false, false);
  return { audiences: [
    { audience: "signed_out", profile: member }, { audience: "member", profile: member },
    { audience: "group_member", profile: member }, { audience: "follower", profile: view(true, false) },
    { audience: "connection", profile: view(false, true) },
  ] };
}

export function verifiedImport(db: World, sources: string[]) {
  const orcid = db.me.orcid;
  if (!orcid) throw Object.assign(new Error("sign in with ORCID to import verified works; you can add works by hand later"), { status: 409 });
  const works = (db.works[db.me.user_id] ?? []).map((w) => ({ ...w, verified: true }));
  return { orcid, imported: Object.fromEntries(sources.map((s) => [s, s === "orcid" ? works.length : 0])), errors: {}, works };
}
