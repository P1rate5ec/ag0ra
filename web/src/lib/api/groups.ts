// Matches services/agora/modules/groups/router.py.
import { http } from "./http";
import type { UserRef } from "./types";

export type AiPolicy = "humans_only" | "read" | "post";
export const AI_POLICIES: { value: AiPolicy; label: string }[] = [
  { value: "humans_only", label: "Humans only: no AI agents" },
  { value: "read", label: "Agents may read, not post" },
  { value: "post", label: "Agents may read and post (always labelled)" },
];
export interface Group {
  id: string;
  name: string;
  description: string;
  kind: string;
  ai_policy: AiPolicy;
  status: string;
  member_count: number;
  max_members: number;
  my_role?: "admin" | "member" | null;
  size_note?: string | null;
  /** The group's chat channel (engine id), for "Open in chat". Null when the group has no channel. */
  chat_channel_id?: string | null;
}
export interface GroupMember extends UserRef {
  role: "admin" | "member";
  joined_at?: string | null;
}

export interface GroupIn {
  name: string;
  description?: string;
  ai_policy?: AiPolicy;
  /** People you are connected with (the API refuses anyone else; others can be invited later). */
  member_ids?: string[];
}

export interface GroupInvite { id: string; group_id: string; group_name: string; invited_by: string }
export interface JoinRequest { id: string; user_id: string; display_name: string; note: string; created_at: string }

const enc = encodeURIComponent;

export const groups = {
  /** Same separate AI-posting opt-in as setAiPolicy: only pass ai_policy "post" after the admin ticked it. */
  create: (body: GroupIn) =>
    http.post<Group>("/groups", body.ai_policy === "post" ? { ...body, confirm_post: true } : body),
  mine: () => http.get<Group[]>("/groups"),
  get: (id: string) => http.get<Group>(`/groups/${encodeURIComponent(id)}`),
  members: (id: string) => http.get<GroupMember[]>(`/groups/${encodeURIComponent(id)}/members`),
  /** AI posting is a separate opt-in: the API returns 422 for "post" unless confirm_post is true. Callers must only
   * pass "post" after the admin ticked the separate posting opt-in (AiPolicyOptIns). */
  setAiPolicy: (id: string, ai_policy: AiPolicy) =>
    http.put<Group>(`/groups/${encodeURIComponent(id)}/ai-policy`, ai_policy === "post" ? { ai_policy, confirm_post: true } : { ai_policy }),
  leave: (id: string) => http.post<unknown>(`/groups/${encodeURIComponent(id)}/leave`),
  /** Invitations to me (pending). */
  invites: () => http.get<GroupInvite[]>("/groups/invites/mine"),
  acceptInvite: (inviteId: string) => http.post<{ status: string; group_id: string }>(`/groups/invites/${enc(inviteId)}/accept`),
  declineInvite: (inviteId: string) => http.post<unknown>(`/groups/invites/${enc(inviteId)}/decline`),
  /** Admin: invite someone I am connected with. */
  invite: (groupId: string, userId: string) => http.post<unknown>(`/groups/${enc(groupId)}/invites`, { user_id: userId }),
  requestJoin: (groupId: string, note = "") => http.post<unknown>(`/groups/${enc(groupId)}/join-requests`, { note }),
  joinRequests: (groupId: string) => http.get<JoinRequest[]>(`/groups/${enc(groupId)}/join-requests`),
  decideJoin: (groupId: string, requestId: string, approve: boolean) =>
    http.post<unknown>(`/groups/${enc(groupId)}/join-requests/${enc(requestId)}/${approve ? "approve" : "decline"}`),
};
