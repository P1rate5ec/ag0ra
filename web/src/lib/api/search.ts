// Matches services/agora/modules/search/router.py.
import { http } from "./http";
import type { MembershipState } from "./groups";

export const SEARCH_TYPES = ["all", "people", "groups", "posts", "papers", "messages"] as const;
export type SearchType = (typeof SEARCH_TYPES)[number];
export type ResultType = Exclude<SearchType, "all">;

export interface SearchResult {
  type: ResultType;
  id: string;
  title: string;
  /** Plain text. Render as text (React escapes it), never as HTML. */
  snippet: string;
  /** A web route ("/profile/u_1"), or an external link for papers ("https://doi.org/..."). */
  url: string;
  score: number;
  member?: boolean;
  /** Groups only: the viewer's own membership state (member, invited, pending, removed, none). */
  state?: MembershipState;
  year?: number | null;
  doi?: string | null;
  mine?: boolean;
}

export interface SearchResponse {
  query: string;
  type: SearchType;
  results: SearchResult[];
  counts: Partial<Record<ResultType, number>>;
  /** Types that could not be searched, with a reason a member can read. */
  unavailable: Partial<Record<ResultType, string>>;
}

export const MIN_QUERY = 2;

export function isSearchType(v: string | null | undefined): v is SearchType {
  return !!v && (SEARCH_TYPES as readonly string[]).includes(v);
}

/** "/search?q=...&type=..." (type left out when "all"). */
export function searchHref(q: string, type: SearchType = "all"): string {
  const qs = new URLSearchParams({ q: q.trim() });
  if (type !== "all") qs.set("type", type);
  return `/search?${qs.toString()}`;
}

export const search = {
  query: (q: string, type: SearchType = "all", limit = 20) =>
    http.get<SearchResponse>("/search", { q, type, limit }),
};
