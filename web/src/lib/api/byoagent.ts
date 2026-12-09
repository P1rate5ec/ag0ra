// Matches services/agora/modules/byoagent (oauth_router.py, router.py). "Connect your AI": members add Agora to the AI
// they already use (Claude, ChatGPT, an IDE) by pasting one link. Free for individuals.
import { http, isMock } from "./http";

export interface ScopeInfo { scope: string; text: string; default?: boolean }
export interface Setup { mcp_url: string; free_for_individuals: boolean; scopes: ScopeInfo[] }
export interface Connection { agent_id: string; app: string; scopes: string[]; connected_at: string; last_used_at: string | null }
export interface Usage {
  plan: string; metered: boolean; calls: number; by_tool: Record<string, number>;
  limits: { label: string; owner_per_day: number; agent_per_minute: number; max_agents: number };
}
export interface ConsentRequest {
  request_id: string; client_name: string; client_id: string; client_kind: "dcr" | "cimd"; client_host: string | null;
  redirect_host: string; loopback: boolean; scopes: ScopeInfo[]; optional_scopes: ScopeInfo[]; expires_at: string;
  /** true only for apps identified by a domain-hosted metadata document; self-registered apps are unverified. */
  verified?: boolean; redirect_uri?: string; warnings?: { code: string; text: string }[];
}

const MOCK_SCOPES: ScopeInfo[] = [
  { scope: "people.search", text: "Search public profiles to find people for you", default: true },
  { scope: "groups.read", text: "Read your groups that allow AI to read", default: true },
  { scope: "drafts.write", text: "Draft group posts for you to approve before they go out", default: true },
  { scope: "connect.draft", text: "Draft connect requests for you to approve (it can never send them)", default: true },
  { scope: "groups.post", text: "Post AI-labelled messages in groups that allow AI to post", default: false },
];
let mockConnections: Connection[] = [
  { agent_id: "ag_1", app: "Claude", scopes: ["people.search", "groups.read"], connected_at: "2026-12-05T10:00:00Z", last_used_at: "2026-12-06T02:00:00Z" },
];
const mock = {
  setup: (): Setup => ({ mcp_url: "https://api.agora.example/mcp", free_for_individuals: true, scopes: MOCK_SCOPES }),
  usage: (): Usage => ({ plan: "individual", metered: false, calls: 42, by_tool: { search_people: 30, whoami: 12 },
    limits: { label: "Free", owner_per_day: 2000, agent_per_minute: 30, max_agents: 10 } }),
  request: (id: string): ConsentRequest => ({
    request_id: id, client_name: "Claude", client_id: "cli_mock", client_kind: "dcr", client_host: null, redirect_host: "claude.ai",
    loopback: false, scopes: MOCK_SCOPES.filter((s) => s.default), optional_scopes: MOCK_SCOPES.filter((s) => !s.default),
    verified: false, redirect_uri: "https://claude.ai/api/mcp/auth_callback",
    warnings: [{ code: "unverified", text: "This app registered itself. Agora cannot confirm who made it or that its name is true." }],
    expires_at: new Date(Date.now() + 600_000).toISOString(),
  }),
};

export const byoagent = {
  setup: () => (isMock() ? Promise.resolve(mock.setup()) : http.get<Setup>("/byoagent/setup")),
  usage: () => (isMock() ? Promise.resolve(mock.usage()) : http.get<Usage>("/byoagent/usage")),
  connections: () => (isMock() ? Promise.resolve([...mockConnections]) : http.get<Connection[]>("/byoagent/connections")),
  disconnect: (agentId: string) => {
    if (isMock()) { mockConnections = mockConnections.filter((c) => c.agent_id !== agentId); return Promise.resolve(undefined); }
    return http.del<unknown>(`/byoagent/agents/${encodeURIComponent(agentId)}`);
  },
  request: (id: string) => (isMock() ? Promise.resolve(mock.request(id)) : http.get<ConsentRequest>(`/byoagent/oauth/requests/${encodeURIComponent(id)}`)),
  approve: (id: string, scopes: string[]) => (isMock() ? Promise.resolve({ redirect_to: "about:blank#approved" })
    : http.post<{ redirect_to: string }>(`/byoagent/oauth/requests/${encodeURIComponent(id)}/approve`, { scopes })),
  deny: (id: string) => (isMock() ? Promise.resolve({ redirect_to: "about:blank#denied" })
    : http.post<{ redirect_to: string }>(`/byoagent/oauth/requests/${encodeURIComponent(id)}/deny`, {})),
};
