// Personal safety controls and account status. Matches services/agora/modules/moderation/safety_routes.py and the
// /moderation/blocks, /moderation/me/actions, /moderation/actions/{id}/appeal routes in router.py, plus
// GET /requests/incoming?folder=filtered (services/agora/modules/requests/router.py).
import { http } from "./http";

export interface Person { user_id: string; display_name: string; created_at?: string | null }
export type MuteDuration = "1d" | "7d" | "30d" | "forever";
export interface MutedWord { id: string; phrase: string; expires_at: string | null; created_at?: string | null }
export type ContactAllow = "everyone" | "fields" | "groups" | "nobody";
export type ContactOutside = "filter" | "refuse";
export interface ContactPrefs { allow: ContactAllow; outside: ContactOutside; limited: boolean }

export type ReportStatus = "received" | "in_review" | "resolved";
export type ReportOutcome = "no_action" | "warning" | "content_removed" | "account_action" | null;
export interface MyReport { id: string; kind: string; target_id: string; reason: string; status: ReportStatus; outcome: ReportOutcome; created_at: string }

export type AppealStatus = "open" | "upheld" | "overturned";
export interface MyAction {
  id: string;
  kind: "warn" | "remove_content" | "suspend" | "ban";
  reason: string;
  active: boolean;
  created_at: string;
  reason_category: string;
  content: { kind: string; target_id: string } | null;
  appeal: { id: string; status: AppealStatus; decision_note: string } | null;
}
export interface FilteredRequest { id: string; from_user_id: string; note: string; created_at: string; folder?: string }

export const DURATIONS: { value: MuteDuration; label: string }[] = [
  { value: "1d", label: "1 day" }, { value: "7d", label: "7 days" }, { value: "30d", label: "30 days" }, { value: "forever", label: "Until I remove it" },
];
export const ALLOW_OPTIONS: { value: ContactAllow; label: string }[] = [
  { value: "everyone", label: "Everyone" },
  { value: "fields", label: "People in my fields" },
  { value: "groups", label: "People I share a group with" },
  { value: "nobody", label: "Nobody" },
];
export const ACTION_LABELS: Record<MyAction["kind"], string> = {
  warn: "Warning", remove_content: "Content removed", suspend: "Account paused", ban: "Account closed",
};
export const REASON_LABELS: Record<string, string> = {
  spam: "Spam", harassment: "Harassment", hate: "Hate", sexual: "Sexual content", violence: "Violence or threats",
  self_harm: "Self-harm", impersonation: "Impersonation", scam: "Scam", minor: "Safety of a young person", other: "Other",
};
export const REPORT_STATUS_LABELS: Record<ReportStatus, string> = { received: "Received", in_review: "Being reviewed", resolved: "Reviewed" };
export const OUTCOME_LABELS: Record<Exclude<ReportOutcome, null>, string> = {
  no_action: "No rule was broken", warning: "The member was warned", content_removed: "The content was removed",
  account_action: "Action was taken on the account",
};
export const APPEAL_LABELS: Record<AppealStatus, string> = { open: "Appeal under review", upheld: "Appeal reviewed: decision kept", overturned: "Appeal accepted: decision reversed" };

const id = encodeURIComponent;

export const safety = {
  blocks: async (): Promise<Person[]> =>
    (await http.get<{ blocked_id: string; display_name?: string; created_at?: string }[]>("/moderation/blocks"))
      .map((b) => ({ user_id: b.blocked_id, display_name: b.display_name ?? b.blocked_id, created_at: b.created_at ?? null })),
  unblock: (userId: string) => http.del<{ removed: boolean }>(`/moderation/blocks/${id(userId)}`),
  mutes: () => http.get<Person[]>("/moderation/mutes"),
  mute: (userId: string) => http.post<{ user_id: string }>(`/moderation/mutes/${id(userId)}`),
  unmute: (userId: string) => http.del<{ removed: boolean }>(`/moderation/mutes/${id(userId)}`),
  restricts: () => http.get<Person[]>("/moderation/restricts"),
  restrict: (userId: string) => http.post<{ user_id: string }>(`/moderation/restricts/${id(userId)}`),
  unrestrict: (userId: string) => http.del<{ removed: boolean }>(`/moderation/restricts/${id(userId)}`),
  mutedWords: () => http.get<MutedWord[]>("/moderation/muted-words"),
  addMutedWord: (phrase: string, duration: MuteDuration) => http.post<MutedWord>("/moderation/muted-words", { phrase, duration }),
  removeMutedWord: (wordId: string) => http.del<{ removed: boolean }>(`/moderation/muted-words/${id(wordId)}`),
  contactPrefs: () => http.get<ContactPrefs>("/moderation/contact-prefs"),
  setContactPrefs: (allow: ContactAllow, outside: ContactOutside) => http.put<ContactPrefs>("/moderation/contact-prefs", { allow, outside }),
  filteredRequests: () => http.get<FilteredRequest[]>("/requests/incoming", { folder: "filtered" }),
  myReports: () => http.get<MyReport[]>("/moderation/reports/mine"),
  myActions: () => http.get<MyAction[]>("/moderation/me/actions"),
  appeal: (actionId: string, text: string) =>
    http.post<{ id: string; status: AppealStatus }>(`/moderation/actions/${id(actionId)}/appeal`, { text }),
};
