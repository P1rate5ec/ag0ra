// Matches services/agora/modules/chat/router.py (the Chats screen: previews, unread state, exact deep links).
import { http } from "./http";

export type ChatAccountStatus = "ready" | "pending" | "failed" | "unavailable";
export type ChatMembership = "member" | "pending" | "failed" | "unavailable";
export interface ChatAccount {
  status: ChatAccountStatus;
  attempts: number;
  last_attempt_at: string | null;
  can_retry: boolean;
}
export interface ChatLastMessage {
  id: string;
  at: string | null;
  topic: string | null;
  sender_name: string;
  sender_is_me: boolean;
  /** Plain one-line preview (max 120 chars); null when hidden (sender blocked). Never stored by Agora. */
  preview: string | null;
  hidden: "blocked" | null;
}
export interface ChatConversation {
  conversation_id: string;
  kind: "group" | "dm";
  title: string;
  group_id: string | null;
  user_ids: string[];
  membership: ChatMembership;
  /** False when the engine could not be read for this conversation (no preview). */
  available: boolean;
  last_message: ChatLastMessage | null;
  unread: number;
  /** More unread than the engine window shows ("50+"). */
  unread_capped: boolean;
  /** The chat engine's hash route (`#narrow/...`); `url` is absolute when the server knows the public chat URL. */
  narrow: string;
  url: string | null;
  latest_narrow: string | null;
  latest_url: string | null;
}
export interface ChatOverview {
  account: ChatAccount;
  engine: "ok" | "unreachable" | "no_account" | "unsupported";
  unread_source: "agora" | "engine+agora";
  chat_url: string | null;
  total_unread: number;
  conversations: ChatConversation[];
}
export interface ChatStatus {
  account: ChatAccount;
  groups: { group_id: string; title: string; membership: ChatMembership }[];
}

/** Fired on window after the member's chat read state changes, so the nav badge refreshes at once. */
export const CHAT_READ_EVENT = "agora:chat-read";
function announce(): void {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(CHAT_READ_EVENT));
}

export const chat = {
  conversations: () => http.get<ChatOverview>("/chat/conversations"),
  conversation: (id: string) => http.get<ChatOverview & { conversation: ChatConversation }>("/chat/conversation", { id }),
  unread: () => http.get<{ total: number; conversations: number; engine: string }>("/chat/unread"),
  markRead: async (conversationId: string, messageId: string) => {
    const r = await http.post<{ conversation_id: string; message_id: string }>("/chat/conversations/read",
      { conversation_id: conversationId, message_id: messageId });
    announce();
    return r;
  },
  readAll: async () => {
    const r = await http.post<{ marked: number }>("/chat/read-all");
    announce();
    return r;
  },
  status: () => http.get<ChatStatus>("/chat/status"),
  retry: () => http.post<{ account: { queued: boolean; retry_after: number }; channels_requeued: number }>("/chat/status/retry"),
};
