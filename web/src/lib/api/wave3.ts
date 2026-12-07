// Matches the Tickles and Idea Market backend routers (API prefix /v1).
import { http } from "./http";

export type TickleKind = "hypothetical" | "worldbuilding" | "scifi_real";
export type TickleVisibility = "public" | "private";
export interface CanonEntry {
  id: string;
  position: number;
  text: string;
  author_id: string;
  by_agent: boolean;
  proposal_id: string | null;
  parent_canon_id: string | null;
  status: string;
  created_at: string;
}
export interface RealityMeterValue { median: number | null; count: number }
export interface Tickle {
  id: string;
  group_id: string;
  title: string;
  premise: string;
  kind: TickleKind;
  visibility: TickleVisibility;
  status?: string;
  created_by?: string;
  created_at?: string;
  is_member?: boolean;
  /** Only on GET /tickles/{id} and POST /tickles. */
  canon?: CanonEntry[];
  threshold?: number;
  member_count?: number;
  reality_meter?: RealityMeterValue;
}
export interface TickleIn { group_id: string; title: string; premise: string; kind: TickleKind; visibility: TickleVisibility }
export interface Proposal {
  id: string;
  tickle_id?: string;
  proposer_id?: string;
  text: string;
  status: "open" | "accepted" | "rejected";
  close_reason?: "outvoted" | "expired" | null;
  yes: number;
  no: number;
  threshold?: number;
  member_count?: number;
  my_vote?: "yes" | "no" | null;
  canon_id?: string | null;
  by_agent?: boolean;
  parent_canon_id?: string | null;
  created_at?: string;
  expires_at?: string | null;
  closed_at?: string | null;
}

export interface IdeaTerms { revenue_share_pct: number; years: number; cap_minor?: number | null; credit?: boolean; note?: string }
export interface IdeaScores {
  count: number;
  novelty?: number | null;
  specificity?: number | null;
  feasibility?: number | null;
  overall?: number | null;
}
export interface PriorArtSimilar { title: string; source: string; score: number }
export interface PriorArt { novelty: number; similar: PriorArtSimilar[]; basis?: string; checked_at?: string }
export interface Idea {
  id: string;
  title: string;
  teaser: string;
  fields: string[];
  scores?: IdeaScores | null;
  prior_art?: PriorArt | null;
  status: string;
  terms?: IdeaTerms | null;
  owner_id?: string;
  seal_id?: string | null;
  sha256?: string;
  created_at?: string | null;
}
/** GET /ideas/{id} (and POST /ideas): the card plus the gated full text. */
export interface IdeaDetailWire extends Idea {
  full_text: string | null;
  full_text_visible: boolean;
  notice?: string;
  matching_enabled?: boolean;
}
export interface IdeaIn { title: string; teaser: string; full_text: string; fields: string[]; terms?: IdeaTerms }
export interface PriorArtResult extends Partial<PriorArt> { id: string; notice?: string }
export interface ScoreIn { novelty: number; specificity: number; feasibility: number; note?: string }
export interface IdeaMatch {
  id: string;
  status: "proposed" | "accepted" | "declined" | "signed" | string;
  idea_id: string;
  idea?: Idea | null;
  owner_id: string;
  builder_id: string;
  role: "owner" | "builder";
  pitch?: string;
  terms?: IdeaTerms | null;
  agreement?: string;
  agreement_sha256?: string | null;
  overlap_check?: "done" | "skipped" | "failed" | null;
  overlap?: unknown;
  owner_signed: boolean;
  builder_signed: boolean;
  can_read_full_text: boolean;
  deal_id: string | null;
  created_at?: string | null;
  notice?: string;
}

const e = encodeURIComponent;
export const DEFAULT_TERMS: IdeaTerms = { revenue_share_pct: 5, years: 5 };

export const tickles = {
  list: (q: { group_id?: string; visibility?: string } = {}) => http.get<{ items: Tickle[] }>("/tickles", q),
  get: (id: string) => http.get<Tickle>(`/tickles/${e(id)}`),
  create: (b: TickleIn) => http.post<Tickle>("/tickles", b),
  proposals: (id: string, status?: string) => http.get<{ items: Proposal[] }>(`/tickles/${e(id)}/proposals`, { status }),
  propose: (id: string, text: string, parent_canon_id?: string) =>
    http.post<Proposal>(`/tickles/${e(id)}/proposals`, { text, ...(parent_canon_id ? { parent_canon_id } : {}) }),
  vote: (pid: string, vote: "yes" | "no") => http.post<Proposal>(`/tickles/proposals/${e(pid)}/vote`, { vote }),
  reality: (id: string, score: number) => http.post<{ tickle_id: string; reality_meter: RealityMeterValue }>(`/tickles/${e(id)}/reality`, { score }),
};

export const ideaMarket = {
  list: (q: { field?: string; mine?: boolean } = {}) =>
    http.get<{ items: Idea[]; notice?: string; matching_enabled?: boolean }>("/ideamarket/ideas", { field: q.field, mine: q.mine ? 1 : undefined }),
  get: (id: string) => http.get<IdeaDetailWire>(`/ideamarket/ideas/${e(id)}`),
  create: (b: IdeaIn) => http.post<IdeaDetailWire>("/ideamarket/ideas", b),
  withdraw: (id: string) => http.post<Idea>(`/ideamarket/ideas/${e(id)}/withdraw`),
  priorArt: (id: string) => http.post<PriorArtResult>(`/ideamarket/ideas/${e(id)}/prior-art`),
  score: (id: string, s: ScoreIn) => http.post<{ id: string; scores: IdeaScores }>(`/ideamarket/ideas/${e(id)}/scores`, s),
  /** Overlap check: builder only, allowed only after both sides signed (409 before). */
  overlap: (mid: string, existing_work: string) =>
    http.post<IdeaMatch>(`/ideamarket/matches/${e(mid)}/overlap`, { existing_work }),
  /** `existing_work` is accepted but ignored by the server; use `overlap` after signing. */
  interest: (id: string, pitch: string, existing_work?: string) =>
    http.post<IdeaMatch>(`/ideamarket/ideas/${e(id)}/interest`, { pitch, ...(existing_work ? { existing_work } : {}) }),
  matches: () => http.get<{ items: IdeaMatch[] }>("/ideamarket/matches", { mine: 1 }),
  match: (mid: string) => http.get<IdeaMatch>(`/ideamarket/matches/${e(mid)}`),
  accept: (mid: string) => http.post<IdeaMatch>(`/ideamarket/matches/${e(mid)}/accept`),
  decline: (mid: string) => http.post<IdeaMatch>(`/ideamarket/matches/${e(mid)}/decline`),
  sign: (mid: string) => http.post<IdeaMatch>(`/ideamarket/matches/${e(mid)}/sign`),
  deal: (mid: string, amount_minor: number, currency = "USD") =>
    http.post<IdeaMatch>(`/ideamarket/matches/${e(mid)}/deal`, { amount_minor, currency }),
};

/** True for 403/404 style responses that mean the feature is off or not available to this user. */
export function notEnabled(err: string | null): boolean {
  return !!err && /feature not enabled|not found|forbidden|403|404/i.test(err);
}
