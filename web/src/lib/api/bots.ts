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

export interface BotDm {
  conversation_id: string;
  bot: Bot;
  created: boolean;
}

export const bots = {
  forGroup: (groupId: string) => http.get<Bot[]>(`/bots/groups/${encodeURIComponent(groupId)}`),
  directory: () => http.get<Bot[]>("/bots/directory"),
  // The chat engine lets only Agora start direct messages: Agora opens member + bot + its own bridge bot.
  openDm: (botId: string) => http.post<BotDm>(`/bots/${encodeURIComponent(botId)}/dm`),
  myDms: () => http.get<BotDm[]>("/bots/dms"),
};
