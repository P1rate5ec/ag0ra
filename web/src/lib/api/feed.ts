// Matches services/agora/modules/feed/router.py. The API proxies the Mastodon home timeline (and filters blocked
// authors), so Home uses it; ./mastodon.ts is the direct Mastodon client.
import { http } from "./http";
import type { UserRef } from "./types";

export interface FeedStatus {
  id: string;
  account_id: string;
  text: string;
  created_at: string;
  replies?: number;
  reblogs?: number;
  favourites?: number;
  url?: string | null;
  author: (UserRef & Record<string, unknown>) | null;
  discuss_group_id?: string | null;
  score?: number;
  in_network?: boolean;
}
export interface FeedSuggestions {
  people: (UserRef & { score?: number; why?: string })[];
  groups: { group_id: string; name: string; status_id?: string | null }[];
}

export interface Timeline {
  items: FeedStatus[];
  feed_linked?: boolean;
}

export const feed = {
  /** Post to your own feed (needs "Connect your feed"); the API refuses with 400 until it is connected. */
  post: (text: string, visibility: "public" | "unlisted" | "private" = "public") =>
    http.post<{ status_id: string }>("/feed/posts", { text, visibility }),
  home: async (limit = 40) => (await http.get<Timeline>("/feed/home", { limit })).items,
  forYou: async (limit = 40) => (await http.get<Timeline>("/feed/for-you", { limit })).items,
  /** Same lists with `feed_linked` (false until the member connects their feed: show "Connect your feed"). */
  homeTimeline: (limit = 40) => http.get<Timeline>("/feed/home", { limit }),
  forYouTimeline: (limit = 40) => http.get<Timeline>("/feed/for-you", { limit }),
  suggestions: (limit = 5) => http.get<FeedSuggestions>("/feed/suggestions", { limit }),
  follow: (userId: string) => http.post<{ following: boolean }>(`/feed/follow/${encodeURIComponent(userId)}`),
  unfollow: (userId: string) => http.del<{ following: boolean }>(`/feed/follow/${encodeURIComponent(userId)}`),
  discuss: (statusId: string) => http.post<{ group_id?: string; id?: string }>(`/feed/posts/${encodeURIComponent(statusId)}/discuss`),
};
