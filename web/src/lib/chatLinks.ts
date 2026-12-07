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
