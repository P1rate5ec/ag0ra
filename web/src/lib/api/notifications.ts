// Matches services/agora/modules/notifications/router.py (merged list: source agora | chat | feed).
import { http } from "./http";
import { FEATURES } from "../features";
import { chatsHref } from "../chatLinks";

export interface Notification {
  id: string;
  kind: string;
  source: "agora" | "chat" | "feed";
  title: string;
  body: string;
  data: Record<string, unknown>;
  read: boolean;
  created_at: string;
}
export type ChannelFlags = { in_app: boolean; push: boolean; email_digest: boolean };
export interface NotificationPrefs {
  kinds: Record<string, Partial<ChannelFlags>>;
  defaults: ChannelFlags;
  quiet_start: string | null;
  quiet_end: string | null;
  timezone: string | null;
  push_include_body: boolean;
  /** Pause all: ISO end time, or null (see paused_indefinitely). Security notices are never paused. */
  paused_until?: string | null;
  paused_indefinitely?: boolean;
  email_include_body?: boolean;
  email_opt_out?: boolean;
}

const e = encodeURIComponent;
const str = (v: unknown): string | null => (typeof v === "string" && v ? v : null);
/** Kinds without a module prefix (core flows) -> page. */
const PLAIN: Record<string, string> = {
  connect_request: "/requests", request_accepted: "/requests", interview_rating_due: "/requests",
  group_interview: "/requests", group_interview_decision: "/requests", group_invite: "/chats",
  group_join_request: "/chats", group_join_approved: "/chats", club_session_reminder: "/chats",
  club_session_scheduled: "/chats", blindvalidation: "/blind-validation", ifwevanish: "/if-we-vanish",
};
/** Module prefixes whose screen is not the registry entry of the same module. */
const CUSTOM: Record<string, string> = {
  escrow: "/escrow", ideamarket: "/idea-market", tickles: "/tickles", vault: "/vault", moderation: "/settings",
  requests: "/requests", matching: "/discover", feed: "/home", groups: "/chats",
  reputation: "/reputation",
};

/** In-app link for a notification (review 736d350 #14: no notifier sets `data.link`, so derive it from the kind and
 * the ids in `data`). A `data.link` starting with "/" still wins. Unknown kinds: null (title without a link). */
export function notificationLink(n: Notification): string | null {
  const d = n.data ?? {};
  const explicit = str(d.link);
  if (explicit?.startsWith("/")) return explicit;
  const prefix = n.kind.includes(".") ? n.kind.split(".")[0]! : n.kind.startsWith("escrow_") ? "escrow" : "";
  const deal = str(d.deal_id);
  if (deal) return `/escrow/${e(deal)}`;
  // Chat messages land on the same conversation the Chats list shows (Kimi chat contract).
  const conversation = n.source === "chat" ? str(d.conversation_id) ?? str(d.channel_id) : null;
  if (conversation) return chatsHref(conversation);
  const group = str(d.group_id);
  if (group && (n.source === "chat" || prefix === "groups" || n.kind.startsWith("group_") || n.kind.startsWith("club_"))) {
    return `/chats/${e(group)}`;
  }
  if (prefix === "ideamarket" && str(d.idea_id)) return `/idea-market/${e(str(d.idea_id)!)}`;
  if (prefix === "tickles" && str(d.tickle_id)) return `/tickles/${e(str(d.tickle_id)!)}`;
  if (n.source === "feed") return "/home";
  if (n.source === "chat") return "/chats";
  if (PLAIN[n.kind]) return PLAIN[n.kind]!;
  if (CUSTOM[prefix]) return CUSTOM[prefix]!;
  const f = prefix ? FEATURES.find((x) => x.module === prefix) : undefined;
  return f ? `/${f.slug}` : null;
}

export const notifications = {
  list: async (unreadOnly = false) =>
    (await http.get<{ items: Notification[]; unread_count: number }>("/notifications", { unread_only: unreadOnly || undefined })).items,
  /** One page; `next_before` (null on the last page) goes back in as `before` for older items. */
  page: (before?: string | null) =>
    http.get<{ items: Notification[]; unread_count: number; next_before?: string | null }>("/notifications", { before: before ?? undefined }),
  unreadCount: async () => (await http.get<{ unread_count: number }>("/notifications/unread-count")).unread_count,
  markRead: (id: string) => http.post<unknown>(`/notifications/${encodeURIComponent(id)}/read`),
  markAllRead: () => http.post<unknown>("/notifications/read-all"),
  prefs: () => http.get<NotificationPrefs>("/notifications/preferences"),
  setPrefs: (p: Partial<Pick<NotificationPrefs, "kinds" | "quiet_start" | "quiet_end" | "timezone" | "push_include_body">>) =>
    http.put<NotificationPrefs>("/notifications/preferences", p),
};
