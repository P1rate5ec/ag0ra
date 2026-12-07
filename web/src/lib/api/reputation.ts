// Matches services/agora/modules/reputation/router.py. Names are final; numbers are proposals (see its README).
import { http } from "./http";

export type RankVisibility = "public" | "connections" | "private";
export type AwardKind = "peer" | "prime_radiant" | "vault" | "seldon_crisis" | "whisper_ship";

export interface Rank {
  tier: string;
  level: string;
  name: string;
  step: number;
  steps: number;
  radiants: number;
  parsecs: number;
  next_at: number | null;
  next_name: string | null;
  progress: number;
}
export interface Credit {
  id: string;
  amount: number;
  requested: number;
  source_event: string;
  source_id: string;
  reversal: boolean;
  reason: string;
  created_at: string;
}
export interface Award {
  id: string;
  kind: AwardKind;
  name: string;
  group_id: string | null;
  target_kind: string | null;
  target_id: string | null;
  visible: boolean;
  revoked: boolean;
  created_at: string;
  giver_id?: string;
  receiver_id?: string;
  note?: string;
}
export interface ReputationSettings {
  rank_visibility: RankVisibility;
  under_review: boolean;
  visibility_levels: RankVisibility[];
}
export interface MyReputation {
  user_id: string;
  rank: Rank;
  recent: Credit[];
  awards: Award[];
  chronons: number;
  vectors: { field: string; share: number }[];
  unlocks: string[];
  peer_awards_left: number;
  settings: ReputationSettings;
  proposal: boolean;
}
export interface PublicRank {
  user_id: string;
  visible: boolean;
  under_review?: boolean;
  rank?: Pick<Rank, "tier" | "level" | "name" | "step" | "steps" | "parsecs"> | null;
  awards?: Award[];
}
export interface Ladder {
  points: string;
  radiants_per_parsec: number;
  mascot: string;
  tiers: string[];
  levels: string[];
  steps: { step: number; tier: string; level: string; radiants: number }[];
  awards: { kind: AwardKind; name: string; radiants: number }[];
  earn: { event: string; amount: number }[];
  proposal: boolean;
  note: string;
}

export const RANK_VISIBILITY: { value: RankVisibility; label: string }[] = [
  { value: "public", label: "Public" },
  { value: "connections", label: "Connections only" },
  { value: "private", label: "Just me" },
];

/** Plain words for ledger sources (event names stay internal). */
const SOURCES: Record<string, string> = {
  "assists.accepted": "An assist you gave was accepted",
  "interview.rated": "Rated a good fit after an interview",
  "request.accepted": "Connection made",
  "missingpiece.resolved": "You supplied a missing piece",
  "referee.answered": "Referee answer",
  "publishing.review_submitted": "Peer review submitted",
  "outsidetesters.finding_accepted": "Outside Testers finding accepted",
  "ledger.contribution_confirmed": "Contribution confirmed",
  "award.peer": "Peer award",
  "award.prime_radiant": "The Prime Radiant",
  "award.vault": "The Vault",
  "award.seldon_crisis": "Seldon Crisis",
  "award.whisper_ship": "The Whisper-Ship",
};
export function sourceLabel(event: string): string {
  return SOURCES[event] ?? event.replace(/[._]/g, " ");
}

const e = encodeURIComponent;
export const reputation = {
  ladder: () => http.get<Ladder>("/reputation/ladder"),
  me: () => http.get<MyReputation>("/reputation/me"),
  settings: () => http.get<ReputationSettings>("/reputation/settings"),
  setVisibility: (rank_visibility: RankVisibility) => http.put<ReputationSettings>("/reputation/settings", { rank_visibility }),
  user: (userId: string) => http.get<PublicRank>(`/reputation/user/${e(userId)}`),
  giveAward: (body: { kind: AwardKind; receiver_id: string; group_id?: string; target_kind?: string; target_id?: string; note?: string }) =>
    http.post<Award>("/reputation/awards", body),
  setAwardVisible: (id: string, visible: boolean) => http.post<Award>(`/reputation/awards/${e(id)}/visibility`, { visible }),
};
