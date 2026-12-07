// Matches services/agora/modules/matching/router.py.
import { http } from "./http";

export interface Suggestion {
  user_id: string;
  display_name: string;
  headline?: string;
  fields: string[];
  score: number;
  why: string;
  cross_field: boolean;
  shared_methods?: string[];
  shared_topics?: string[];
}

export interface Collision {
  user_id: string;
  display_name: string;
  bridge: string;
  week: string;
  score?: number;
}
export interface CollisionState {
  opted_in: boolean;
  collision: Collision | null;
}

export const matching = {
  suggestions: async (limit = 20) => (await http.get<{ items: Suggestion[] }>("/matching/suggestions", { limit })).items,
  saved: async () => (await http.get<{ items: Suggestion[] }>("/matching/saved")).items,
  save: (userId: string) => http.post<{ ok: boolean }>(`/matching/suggestions/${encodeURIComponent(userId)}/save`),
  skip: (userId: string) => http.post<{ ok: boolean }>(`/matching/suggestions/${encodeURIComponent(userId)}/skip`),
  collision: () => http.get<CollisionState>("/matching/collision/current"),
  collisionOptIn: (on: boolean) => http.post<Record<string, unknown>>(`/matching/collision/${on ? "opt-in" : "opt-out"}`),
};
