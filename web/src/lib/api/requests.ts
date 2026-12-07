// Matches services/agora/modules/requests/router.py. The API returns user ids only, so names are resolved via
// GET /profile/{id} (best effort). Connect/accept are require_human on the API.
import { http } from "./http";
import { profile } from "./profile";
import type { UserRef } from "./types";

export type RequestStatus = "pending" | "accepted" | "declined" | "withdrawn" | "expired";
interface RequestWire {
  id: string; from_user_id: string; to_user_id: string; note: string;
  proposed_time: string | null; status: RequestStatus; created_at: string;
}
export interface ConnectRequest {
  /** Present right after accept: the intro chat + Jitsi link opened by the bridge. */
  interview?: Interview;
  id: string;
  from_user: UserRef;
  to_user: UserRef;
  note: string;
  status: RequestStatus;
  created_at: string;
}
export interface Interview {
  id: string; kind: string; conversation_id: string | null; jitsi_url: string | null; status: string;
  /** From GET /requests/interviews (pair calls): who the call is with. */
  other_display_name?: string | null;
}
export interface Connection extends UserRef {
  /** The intro chat opened when the request was accepted ("dm:<ids>"), null if none. */
  conversation_id?: string | null;
}

async function names(ids: string[]): Promise<Record<string, string>> {
  const uniq = [...new Set(ids)];
  const pairs = await Promise.all(uniq.map(async (id) => {
    try {
      return [id, (await profile.get(id)).display_name || id] as const;
    } catch {
      return [id, id] as const;
    }
  }));
  return Object.fromEntries(pairs);
}

async function hydrate(rows: RequestWire[]): Promise<ConnectRequest[]> {
  const n = await names(rows.flatMap((r) => [r.from_user_id, r.to_user_id]));
  return rows.map((r) => ({
    id: r.id, note: r.note, status: r.status, created_at: r.created_at,
    from_user: { user_id: r.from_user_id, display_name: n[r.from_user_id] ?? r.from_user_id },
    to_user: { user_id: r.to_user_id, display_name: n[r.to_user_id] ?? r.to_user_id },
  }));
}
const one = async (r: RequestWire) => (await hydrate([r]))[0]!;

export const requests = {
  list: async (box: "incoming" | "outgoing") => hydrate(await http.get<RequestWire[]>(`/requests/${box}`)),
  send: async (toUserId: string, note: string) => one(await http.post<RequestWire>("/requests", { to_user_id: toUserId, note })),
  accept: async (id: string): Promise<ConnectRequest> => {
    const res = await http.post<{ request: RequestWire; interview: Interview }>(`/requests/${encodeURIComponent(id)}/accept`);
    return { ...(await one(res.request)), interview: res.interview };
  },
  decline: async (id: string) => one(await http.post<RequestWire>(`/requests/${encodeURIComponent(id)}/decline`)),
  withdraw: async (id: string) => one(await http.post<RequestWire>(`/requests/${encodeURIComponent(id)}/withdraw`)),
  connections: async (): Promise<Connection[]> => {
    const rows = await http.get<{ user_id: string; display_name: string; conversation_id: string | null }[]>(
      "/requests/connections", { detail: true });
    return rows.map((r) => ({ user_id: r.user_id, display_name: r.display_name || r.user_id, conversation_id: r.conversation_id }));
  },
  disconnect: (userId: string) => http.del<void>(`/requests/connections/${encodeURIComponent(userId)}`),
  /** My intro calls (both sides of an accepted request; the list endpoints only return pending requests). */
  interviews: () => http.get<Interview[]>("/requests/interviews"),
  rateInterview: (interviewId: string, goodFit: boolean, note = "") =>
    http.post<Record<string, unknown>>(`/requests/interviews/${encodeURIComponent(interviewId)}/rate`, { good_fit: goodFit, note }),
};
