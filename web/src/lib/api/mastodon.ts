/**
 * Mastodon REST API (home timeline), called directly with the same login.
 * TODO(reconcile): Mastodon needs its own OAuth token; with Keycloak SSO the Account service should hand one over
 * (or Mastodon accepts the Keycloak token via OIDC). Until then this uses the Agora session token.
 */
import { config } from "@/lib/config";
import { http } from "./http";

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

export const mastodon = {
  homeTimeline: (limit = 20) =>
    http.get<MastodonStatus[]>("/timelines/home", { limit }, `${config.socialUrl}/api/v1`),
};
