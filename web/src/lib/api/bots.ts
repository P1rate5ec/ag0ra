// Matches services/agora/modules/bots/router.py (public_view + install config).
import { http } from "./http";

export interface Bot {
  id: string;
  name: string;
  handle: string;
  description: string;
  kind: string;
  label: string;
  commands: string[];
  is_public: boolean;
  status: string;
  config?: Record<string, unknown>;
}

export const bots = {
  forGroup: (groupId: string) => http.get<Bot[]>(`/bots/groups/${encodeURIComponent(groupId)}`),
  directory: () => http.get<Bot[]>("/bots/directory"),
};
