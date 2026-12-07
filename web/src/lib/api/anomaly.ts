// Matches services/agora/modules/anomaly/router.py. Matches carry an opaque `handle` and pen-name persona, never a user id.
// The real id is revealed only by connect-data after both sides consented, and is used once to send the connect request.
import { http } from "./http";
import { requests } from "./requests";

export interface AnomalyMatch {
  match_id: string;
  my_entry_id: string;
  my_consent: boolean | null;
  status: "pending" | "introduced" | "closed";
  message: string;
  introduction?: { handle: string; persona?: { name?: string } | string | null; their_seal?: unknown; note?: string };
}
interface ConnectData { connect_request: { to_user_id: string; message: string } }

const id = encodeURIComponent;

export const anomaly = {
  matches: () => http.get<AnomalyMatch[]>("/anomaly/matches"),
  consent: (matchId: string, consent: boolean) => http.post<AnomalyMatch>(`/anomaly/matches/${id(matchId)}/consent`, { consent }),
  connectData: (matchId: string) => http.post<ConnectData>(`/anomaly/matches/${id(matchId)}/connect-data`),
  /** Mutual consent only (409 before). Sends the connect request; the id never leaves this function. */
  connect: async (matchId: string) => {
    const { connect_request: c } = await anomaly.connectData(matchId);
    return requests.send(c.to_user_id, c.message);
  },
};
