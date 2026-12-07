// Matches services/agora/modules/meet/router.py: a fresh, short-lived signed Jitsi join URL for the signed-in member.
// The URL carries a token: hand it to the browser's location only; never log, store or render it.
import { http } from "./http";

export interface MeetJoin {
  url: string;
  room: string;
  signed: boolean;
  expires_in_s: number;
  moderator: boolean;
  kind: string;
}

export const meet = {
  join: (kind: string, ref: string) =>
    http.get<MeetJoin>(`/meet/${encodeURIComponent(kind)}/${encodeURIComponent(ref)}`),
};
