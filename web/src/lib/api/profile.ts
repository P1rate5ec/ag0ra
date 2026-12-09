// Matches services/agora/modules/profile/{router,schemas}.py.
import { http } from "./http";
import type { Visibility } from "./types";

export const PROFILE_FIELDS = [
  "display_name", "bio", "fields", "methods", "topics", "career_stage", "goals",
  "languages", "timezone", "open_questions", "availability", "links",
] as const;
export type ProfileField = (typeof PROFILE_FIELDS)[number];

export interface Profile {
  user_id: string;
  display_name: string;
  bio: string;
  fields: string[];
  methods: string[];
  topics: string[];
  career_stage: string | null;
  goals: string[];
  languages: string[];
  timezone: string | null;
  open_questions: string[];
  availability: string | null;
  links: Record<string, string>;
  visibility: Partial<Record<ProfileField, Visibility>>;
  agent_shareable?: Partial<Record<ProfileField, boolean>>;
  mastodon_acct?: string | null;
}

export const CHAPTERS = ["you", "intent", "connect"] as const;
export type Chapter = (typeof CHAPTERS)[number];

export interface ChapterState {
  chapter: Chapter;
  fields: string[];
  saved: boolean;
  skipped: boolean;
  saved_at: string | null;
}

export interface OnboardingState {
  steps: { step: string; complete: boolean; skipped: boolean; optional: boolean }[];
  next_step: string | null;
  completed: boolean;
  completeness: number;
  // Chapter flow (services/agora/modules/profile/onboarding.py). Optional: older servers do not send them.
  chapters?: ChapterState[];
  resume_chapter?: Chapter | null;
  current_chapter?: Chapter | null;
  finished?: boolean;
  deferred?: boolean;
  minimum_met?: boolean;
  needs_onboarding?: boolean;
}

export type Audience = "signed_out" | "member" | "group_member" | "follower" | "connection";
export interface ProfilePreview {
  audiences: { audience: Audience; profile: (Partial<Profile> & { user_id: string }) | null }[];
}

export type ProfileIn = Partial<Omit<Profile, "user_id" | "mastodon_acct">>;

/** UI steps (finer than the API's). Each maps to an API step, or to a PATCH / integrations call. */
export const ONBOARDING_STEPS = [
  "basics", "fields", "methods", "topics", "career_stage", "goals", "open_questions", "availability", "visibility", "import",
] as const;
export type OnboardingStep = (typeof ONBOARDING_STEPS)[number];
export const API_STEP: Partial<Record<OnboardingStep, "basics" | "research" | "goals" | "open">> = {
  basics: "basics", fields: "research", methods: "research", topics: "research",
  career_stage: "goals", goals: "goals", open_questions: "open", availability: "open",
};

/** The API omits fields the viewer may not see; fill defaults so screens can rely on arrays. */
export function normalizeProfile(raw: Partial<Profile> & { user_id: string }): Profile {
  return {
    display_name: "", bio: "", fields: [], methods: [], topics: [], career_stage: null, goals: [], languages: [],
    timezone: null, open_questions: [], availability: null, links: {}, visibility: {},
    ...Object.fromEntries(Object.entries(raw).filter(([, v]) => v !== null && v !== undefined)),
    user_id: raw.user_id,
  } as Profile;
}

type Wire = Partial<Profile> & { user_id: string; onboarding?: OnboardingState };

export const profile = {
  me: async () => normalizeProfile(await http.get<Wire>("/profile/me")),
  get: async (userId: string) => normalizeProfile(await http.get<Wire>(`/profile/${encodeURIComponent(userId)}`)),
  update: async (data: ProfileIn) => normalizeProfile(await http.patch<Wire>("/profile/me", data)),
  onboarding: () => http.get<OnboardingState>("/profile/onboarding"),
  /** Saves one UI step. "visibility" goes through PATCH /profile/me; "import" is handled by integrations. */
  onboardingStep: async (step: OnboardingStep, data: ProfileIn, skip = false): Promise<void> => {
    const apiStep = API_STEP[step];
    if (apiStep) {
      await http.put<OnboardingState>("/profile/onboarding", { step: apiStep, data: skip ? {} : data, skip });
    } else if (step === "visibility" && !skip && data.visibility) {
      await http.patch<Wire>("/profile/me", { visibility: data.visibility });
    }
  },
  /** After the last UI step: any required API step the member left empty with "Next" counts as skipped (they can
   * fill it in later from Profile). Without this the server keeps `completed: false` and the app sends the member
   * back to step 1 forever. Returns the final state. */
  finishOnboarding: async (): Promise<OnboardingState> => {
    let state = await http.get<OnboardingState>("/profile/onboarding");
    for (const s of state.steps) {
      if (!s.complete && !s.skipped && !s.optional) {
        state = await http.put<OnboardingState>("/profile/onboarding", { step: s.step, data: {}, skip: true });
      }
    }
    return state;
  },
  /** Save one chapter (only its fields); the server records it, so a reload or a new sign-in resumes after it. */
  saveChapter: (chapter: Chapter, data: ProfileIn, skip = false) =>
    http.put<OnboardingState>(`/profile/onboarding/chapter/${chapter}`, { data: skip ? {} : data, skip }),
  finish: () => http.post<OnboardingState>("/profile/onboarding/finish", {}),
  /** "I'll finish this later": keeps what is saved and stops the redirect to /onboarding. */
  later: () => http.post<OnboardingState>("/profile/onboarding/later", {}),
  /** What each kind of viewer sees, with unsaved visibility choices applied (nothing is saved). */
  preview: (visibility?: ProfileIn["visibility"]) =>
    http.post<ProfilePreview>("/profile/onboarding/preview", visibility ? { visibility } : {}),
  taxonomy: (kind: "fields" | "methods" | "topics", q = "") =>
    http.get<{ kind: string; items: string[] }>("/profile/taxonomy", { kind, q }),
};
