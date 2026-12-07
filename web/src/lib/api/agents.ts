// Matches services/agora/modules/agents/router.py. AI is off by default for private content (privacy promise).
import { http } from "./http";

export interface AiSettings {
  ai_opt_in: boolean;
  allow_prescreen: boolean;
  allow_rooms: boolean;
  shareable_fields: string[];
  tiers: Record<string, "fast" | "standard" | "deep">;
}

export const agents = {
  settings: () => http.get<AiSettings>("/agents/settings"),
  update: (s: Partial<AiSettings>) => http.put<AiSettings>("/agents/settings", s),
};
