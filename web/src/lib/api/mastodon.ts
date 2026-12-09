/**
 * Feed engine access from the browser (audit Kimi M9, decided): the browser NEVER calls the feed engine (Mastodon)
 * and never holds an engine token. Members see only Agora and sign in once (Keycloak SSO); their feed account is
 * created by the engine at their first Keycloak sign-in, and "Connect your feed" (account.feedLink, one OAuth consent
 * click with PKCE) gives the Agora API a per-user token that the API keeps encrypted server-side
 * (services/agora/modules/account/feedlink.py). Every feed read and write goes through the Agora API (/v1/feed/*),
 * which uses that token and filters blocked authors. See docs/security/FEED_TOKENS.md.
 *
 * This module keeps the old `mastodon` export working for any caller, but it now reads through the Agora API.
 */
import { http } from "./http";

/** Shape of a status as the engine returns it (kept for callers that render engine HTML as text). */
export interface MastodonStatus {
  id: string;
  created_at: string;
  url: string | null;
  content: string; // HTML from the server: render as text only (see stripHtml)
  replies_count: number;
  reblogs_count: number;
  favourites_count: number;
  account: { id: string; acct: string; display_name: string; url: string };
}

export function stripHtml(html: string): string {
  return html
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<\/p>\s*<p>/gi, "\n\n")
    .replace(/<[^>]*>/g, "")
    .replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'");
}

/** One status of the Agora feed API (same fields as FeedStatus in ./feed.ts). */
interface AgoraFeedItem {
  id: string;
  account_id: string;
  text: string;
  created_at: string;
  replies?: number;
  reblogs?: number;
  favourites?: number;
  url?: string | null;
  author: { user_id?: string; display_name?: string } | null;
}

export const mastodon = {
  /** The member's home timeline, through the Agora API (the API holds the member's feed token). */
  homeTimeline: async (limit = 20) => (await http.get<{ items: AgoraFeedItem[] }>("/feed/home", { limit })).items,
};
