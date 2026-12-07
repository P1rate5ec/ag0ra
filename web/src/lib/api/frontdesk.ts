// Matches services/agora/modules/frontdesk/router.py. The public desk page is read server-side (no auth).
import { http } from "./http";

export interface PublicDesk {
  slug: string;
  title: string;
  authors?: string[] | string;
  year?: number | null;
  doi?: string | null;
  arxiv_id?: string | null;
  url?: string | null;
  abstract?: string | null;
  /** The API sends the owner as desk_owner; display_name/verified are the older flat names (mock). */
  desk_owner?: { display_name: string | null; verified?: boolean } | null;
  verified_author?: boolean;
  display_name?: string | null;
  verified?: boolean;
  ai_label?: string;
  accepting_questions?: boolean;
  away?: boolean;
  away_message?: string | null;
  top_questions?: { id: string; question: string; answer: string | null; answered_by: string | null; label: string }[];
  join?: { message: string; path: string };
}

export const MOCK_DESK: PublicDesk = {
  slug: "soil-fungi-2026", title: "Soil fungi route nitrogen to seedlings", authors: ["Ada Lovelace", "Grace Hopper"], year: 2026,
  doi: "10.1234/example.2026", abstract: "We show that mycorrhizal networks preferentially route nitrogen to shaded seedlings.",
  display_name: "Ada Lovelace", verified: true, ai_label: "Answered by the desk (AI). May be wrong.", accepting_questions: true,
  away: false, top_questions: [{ id: "q1", question: "Was nitrogen labelled with 15N?", answer: "Yes, 15N-ammonium in all plots.", answered_by: "author", label: "Answered by the author" }],
  join: { message: "Ask this paper's desk anything, or claim your own papers: join Agora.", path: "/join" },
};

/** POST /frontdesk/public/{slug}/ask and GET .../questions/{id} (frontdesk/asking.py asker_view). */
export interface AskResult {
  question_id: string;
  status: string;
  answered: boolean;
  answer: string;
  answered_by: string | null;
  label: string;
  message: string;
  asker_token?: string;
}

export function deskOwner(d: PublicDesk): { name: string | null; verified: boolean } {
  return { name: d.desk_owner?.display_name ?? d.display_name ?? null, verified: Boolean(d.desk_owner?.verified ?? d.verified_author ?? d.verified) };
}

export function publicDeskPath(slug: string): string {
  return `/frontdesk/public/${encodeURIComponent(slug)}`;
}

export const frontdesk = {
  mine: () => http.get<unknown[]>("/frontdesk/desks/mine"),
  create: (identifier: string) => http.post<unknown>("/frontdesk/desks", { identifier }),
  ask: (slug: string, text: string) => http.post<AskResult>(`/frontdesk/public/${encodeURIComponent(slug)}/ask`, { text }),
  /** A visitor without an account proves it asked the question with the token the ask returned (in the body: CORS). */
  poll: (slug: string, questionId: string, askerToken?: string) =>
    http.post<AskResult>(`${publicDeskPath(slug)}/questions/${encodeURIComponent(questionId)}/check`, { asker_token: askerToken ?? "" }),
};
