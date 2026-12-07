// Matches services/agora/modules/moderation/router.py.
import { http } from "./http";

export type ReportTarget = "user" | "chat_message" | "feed_status" | "profile" | "group" | "agent" | "other";
export const REPORT_REASONS = ["spam", "harassment", "hate", "sexual", "violence", "self_harm", "impersonation", "scam", "minor", "other"] as const;
export type ReportReason = (typeof REPORT_REASONS)[number];
export type ResolveAction = "dismiss" | "warn" | "remove_content" | "suspend" | "ban";

export interface Report {
  id: string;
  kind: ReportTarget;
  target_id: string;
  reason: ReportReason;
  status: string;
  created_at: string;
  resolution?: string | null;
  reporter_id?: string;
  details?: string;
  target_user_id?: string | null;
  source?: string;
}

export const moderation = {
  block: (userId: string) => http.post<{ blocked_id: string }>(`/moderation/blocks/${encodeURIComponent(userId)}`),
  unblock: (userId: string) => http.del<{ removed: boolean }>(`/moderation/blocks/${encodeURIComponent(userId)}`),
  blocks: async () => (await http.get<{ blocked_id: string }[]>("/moderation/blocks")).map((b) => b.blocked_id),
  report: (r: { kind: ReportTarget; target_id: string; reason: ReportReason; details?: string; target_user_id?: string }) =>
    http.post<Report>("/moderation/reports", r),
  policy: () => http.get<{ minimum_age: number; summary: string[]; contact_email: string }>("/moderation/policy"),
  queue: (status = "open") => http.get<Report[]>("/moderation/queue", { status }),
  resolve: (id: string, action: ResolveAction, note = "") =>
    http.post<Report>(`/moderation/queue/${encodeURIComponent(id)}/resolve`, { action, note }),
};
