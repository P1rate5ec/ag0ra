// Matches services/agora/modules/feed/router.py. The API proxies the Mastodon home timeline (and filters blocked
// authors), so Home uses it; ./mastodon.ts is the direct Mastodon client.
import { http } from "./http";
import type { UserRef } from "./types";

/** Who can see a post: everyone; everyone but kept out of public lists; followers only; only the people mentioned. */
export type Audience = "public" | "unlisted" | "private" | "direct";

export interface FeedMedia {
  id: string;
  type: "image" | "gifv" | "video" | "audio";
  url: string;
  preview_url: string;
  /** ALT text. */
  description: string;
}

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
  /** For you only (personal ranker): why this post was picked. */
  why?: Why;
  visibility?: Audience;
  in_reply_to_id?: string | null;
  /** Content warning: when set, the body stays folded until the reader opens it. */
  spoiler_text?: string;
  sensitive?: boolean;
  media?: FeedMedia[];
  /** This member's own state (false when unknown). */
  favourited?: boolean;
  reblogged?: boolean;
  bookmarked?: boolean;
  /** The post is this member's own. */
  mine?: boolean;
  /** Set when the post reached the timeline as someone's repost. */
  boosted_by?: UserRef | null;
  timeline_id?: string;
}

export type WhyLead = "yours" | "following" | "repost" | "connection" | "group" | "answers" | "asks" | "match" | "topic" | "taste" | "recent";
export type WhySignal = "answers" | "asks" | "match" | "topic" | "taste" | "follow" | "tie" | "field" | "fresh" | "discussion";
export type WhyAdjustment = "out_of_network" | "seen" | "less" | "author_repeat" | "redundancy";

/** "Why this post?": built only from your own data and things you can already see. */
export interface Why {
  lead: WhyLead;
  source: "following" | "circle" | "similar" | "recent";
  /** Strongest first; `share` is the part of the score this signal carried (0..1). */
  reasons: { code: WhySignal; share: number; fields?: string[]; tie?: "connection" | "group" }[];
  adjustments: { code: WhyAdjustment; factor: number }[];
}

export interface FeedPrefs {
  home_default: "following" | "for_you";
  /** Rank For you with your research profile. */
  personalize: boolean;
  /** Also learn from your likes and saves (off unless you switch it on). */
  learn_from_activity: boolean;
  /** Let For you suggest your public posts to people who don't follow you. */
  recommendable: boolean;
  recommendable_locked: boolean;
  /** Which ranker the server runs: "personal" explains every post; "classic" is the launch ranker. */
  ranker: "classic" | "personal";
  signals: { less: number; more: number; liked: number; saved: number };
}

export interface ForYouAbout {
  mode: "classic" | "personal";
  signals: { code: WhySignal; name: string; description: string; weight: number }[];
  adjustments: { code: WhyAdjustment; description: string }[];
  never_used: string[];
}

/** The counters and own-state an interaction returns. */
export interface FeedState {
  status_id: string;
  favourited: boolean;
  reblogged: boolean;
  bookmarked: boolean;
  favourites: number;
  reblogs: number;
  replies: number;
}

export interface ComposeIn {
  text: string;
  visibility?: Audience;
  media_ids?: string[];
  spoiler_text?: string;
  sensitive?: boolean;
}

/** What posting returns. `status` is the new post as you see it (null if the API could not read it back): show it
 * at once, because the feed engine adds new posts to timelines in a background job. */
export interface Posted {
  status_id: string;
  visibility: Audience;
  status?: FeedStatus | null;
}

export interface FeedThread {
  status: FeedStatus;
  ancestors: FeedStatus[];
  descendants: FeedStatus[];
}

export interface UploadedMedia extends FeedMedia {
  processing?: boolean;
}
export interface FeedSuggestions {
  people: (UserRef & { score?: number; why?: string })[];
  groups: { group_id: string; name: string; status_id?: string | null }[];
}

export interface Timeline {
  items: FeedStatus[];
  feed_linked?: boolean;
  /** For you only. */
  ranker?: "classic" | "personal";
  personalized?: boolean;
  /** Personalisation is on but there is no research profile to rank with yet. */
  cold_start?: boolean;
}

const sid = (id: string) => encodeURIComponent(id);

export const feed = {
  /** Post to your own feed (needs "Connect your feed"); the API refuses with 400 until it is connected. */
  post: (text: string, visibility: Audience = "public") =>
    http.post<{ status_id: string }>("/feed/posts", { text, visibility }),
  /** A post with photos, a content warning and an audience. */
  compose: (body: ComposeIn) => http.post<Posted>("/feed/posts", body),
  /** Reply. Leave `visibility` out to keep the parent's audience; the API never lets a reply reach further. */
  reply: (statusId: string, body: ComposeIn) =>
    http.post<Posted>(`/feed/posts/${sid(statusId)}/replies`, body),
  thread: (statusId: string) => http.get<FeedThread>(`/feed/posts/${sid(statusId)}`),
  remove: (statusId: string) => http.del<{ deleted: boolean }>(`/feed/posts/${sid(statusId)}`),
  like: (statusId: string, on: boolean) =>
    on ? http.post<FeedState>(`/feed/posts/${sid(statusId)}/like`) : http.del<FeedState>(`/feed/posts/${sid(statusId)}/like`),
  repost: (statusId: string, on: boolean) =>
    on ? http.post<FeedState>(`/feed/posts/${sid(statusId)}/repost`, { visibility: "public" })
      : http.del<FeedState>(`/feed/posts/${sid(statusId)}/repost`),
  /** Bookmarks are private: only you see them and the author is not told. */
  bookmark: (statusId: string, on: boolean) =>
    on ? http.post<FeedState>(`/feed/posts/${sid(statusId)}/bookmark`) : http.del<FeedState>(`/feed/posts/${sid(statusId)}/bookmark`),
  bookmarks: (limit = 40) => http.get<Timeline>("/feed/bookmarks", { limit }),
  /** Upload one photo with its ALT text; metadata is stripped by the API before it is stored. */
  uploadPhoto: (file: File, alt: string, onProgress?: (fraction: number) => void) => {
    const form = new FormData();
    form.append("file", file);
    form.append("alt", alt);
    return http.upload<UploadedMedia>("/feed/media", form, onProgress);
  },
  home: async (limit = 40) => (await http.get<Timeline>("/feed/home", { limit })).items,
  forYou: async (limit = 40) => (await http.get<Timeline>("/feed/for-you", { limit })).items,
  /** Same lists with `feed_linked` (false until the member connects their feed: show "Connect your feed"). */
  homeTimeline: (limit = 40) => http.get<Timeline>("/feed/home", { limit }),
  /** `seen`: posts already shown in this tab (kept in the tab only). They go in the request body, never the URL. */
  forYouTimeline: (limit = 40, seen: string[] = []) =>
    seen.length ? http.post<Timeline>("/feed/for-you", { limit, seen }) : http.get<Timeline>("/feed/for-you", { limit }),
  forYouAbout: () => http.get<ForYouAbout>("/feed/for-you/about"),
  preferences: () => http.get<FeedPrefs>("/feed/preferences"),
  setPreferences: (changes: Partial<Pick<FeedPrefs, "home_default" | "personalize" | "learn_from_activity" | "recommendable">>) =>
    http.put<FeedPrefs>("/feed/preferences", changes),
  /** "Show less / more like this" (null takes it back). Private: the author is never told. */
  feedback: (statusId: string, kind: "less" | "more" | null) =>
    kind ? http.post<{ status_id: string; feedback: "less" | "more" }>(`/feed/posts/${sid(statusId)}/feedback`, { kind })
      : http.del<{ status_id: string; feedback: null }>(`/feed/posts/${sid(statusId)}/feedback`),
  /** Forget everything For you learned from your feedback, likes and saves. */
  resetSignals: () => http.del<{ deleted: number }>("/feed/signals"),
  suggestions: (limit = 5) => http.get<FeedSuggestions>("/feed/suggestions", { limit }),
  follow: (userId: string) => http.post<{ following: boolean }>(`/feed/follow/${encodeURIComponent(userId)}`),
  unfollow: (userId: string) => http.del<{ following: boolean }>(`/feed/follow/${encodeURIComponent(userId)}`),
  discuss: (statusId: string) => http.post<{ group_id?: string; id?: string }>(`/feed/posts/${encodeURIComponent(statusId)}/discuss`),
};
