/**
 * Deep links into the chat web app (NEXT_PUBLIC_CHAT_URL). Chat narrows use a hash fragment. The API gives engine ids:
 * a group's `chat_channel_id` and a connection's `conversation_id` ("dm:<id>,<id>,..." = the people in the intro chat,
 * including the bot that opened it). Anything else falls back to the chat inbox.
 */
import { config } from "./config";

export function channelUrl(channelId: string | number): string {
  return `${config.chatUrl}/#narrow/channel/${encodeURIComponent(String(channelId))}`;
}

export function dmUrl(conversationId: string | null | undefined): string {
  const m = /^dm:(\d+(?:,\d+)*)$/.exec(conversationId ?? "");
  if (m) return `${config.chatUrl}/#narrow/dm/${m[1]}-${m[1]!.split(",").length > 2 ? "group" : "dm"}`;
  // older narrow form "dm/<id>-<slug>"
  if (conversationId?.startsWith("dm/")) return `${config.chatUrl}/#narrow/${conversationId.split("/").map(encodeURIComponent).join("/")}`;
  return `${config.chatUrl}/#inbox`;
}

/** Absolute link for a narrow from the chat API (`#narrow/...`): the server's `url` when it knows the public chat
 * URL, else this app's chat URL. Anything that is not a narrow falls back to the chat inbox. */
export function narrowUrl(narrow: string | null | undefined, url?: string | null): string {
  if (url && /^https?:\/\//.test(url)) return url;
  if (narrow && narrow.startsWith("#narrow/")) return `${config.chatUrl}/${narrow}`;
  return `${config.chatUrl}/#inbox`;
}

/** The Agora route that lands on one conversation in the Chats list (notifications and other entries use it). */
export function chatsHref(conversationId: string | null | undefined): string {
  return conversationId ? `/chats?c=${encodeURIComponent(conversationId)}` : "/chats";
}
