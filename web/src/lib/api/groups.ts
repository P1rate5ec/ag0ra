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
  /** private (default: only reachable by invite) or public (listed in the directory; joining still needs approval). */
  visibility?: GroupVisibility;
  my_state?: MembershipState;
}
export type GroupVisibility = "private" | "public";
/** The viewer's own state towards a group (services/agora/modules/groups/states.py). */
export type MembershipState = "member" | "invited" | "pending" | "removed" | "banned" | "none";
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
  visibility?: GroupVisibility;
}

export interface GroupInvite { id: string; group_id: string; group_name: string; invited_by: string }
export interface JoinRequest { id: string; user_id: string; display_name: string; note: string; created_at: string; was_removed?: boolean }

/** A signed invite link (admins only). `path` is `/join/<token>`; the token is `<id>.<signature>`. */
export type InviteLinkStatus = "active" | "revoked" | "expired" | "used_up";
export interface InviteLink {
  id: string; token: string; path: string; expires_at: string; max_uses: number; uses: number;
  status: InviteLinkStatus; created_by: string; created_at: string | null;
}
/** What a link holder may see before joining. `group` is null when the link does not work (any more). Private
 * groups show no description. `group.id` is only given to members. */
export interface LinkPreview {
  status: InviteLinkStatus | "not_allowed";
  expires_at: string;
  group: { id: string | null; name: string; description: string; member_count: number; visibility: GroupVisibility } | null;
  my_state: MembershipState | null;
}
export interface GroupCard {
  id: string; name: string; description: string; kind: string; member_count: number;
  visibility: GroupVisibility; my_state: MembershipState;
}
export interface ExploreResult { groups: GroupCard[]; total: number; query: string }
export interface MyMembership { group_id: string; group_name: string; state: MembershipState }
export interface GroupBan { user_id: string; display_name: string; banned_by: string | null; banned_at: string | null }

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
  update: (groupId: string, body: { name?: string; description?: string; max_members?: number; visibility?: GroupVisibility }) =>
    http.patch<Group>(`/groups/${enc(groupId)}`, body),
  removeMember: (groupId: string, userId: string) => http.del<unknown>(`/groups/${enc(groupId)}/members/${enc(userId)}`),

  // Invite links, previews, states, bans and the public directory (Kimi M10, plan Phase 2 items 5 and 6).
  createLink: (groupId: string, body: { max_uses: number; expires_in_hours: number }) =>
    http.post<InviteLink>(`/groups/${enc(groupId)}/links`, body),
  links: (groupId: string) => http.get<InviteLink[]>(`/groups/${enc(groupId)}/links`),
  revokeLink: (groupId: string, linkId: string) => http.del<InviteLink>(`/groups/${enc(groupId)}/links/${enc(linkId)}`),
  previewLink: (token: string) => http.get<LinkPreview>(`/groups/links/${enc(token)}`),
  acceptLink: (token: string) => http.post<{ status: "member"; group_id: string }>(`/groups/links/${enc(token)}/accept`),
  preview: (groupId: string) => http.get<GroupCard>(`/groups/${enc(groupId)}/preview`),
  explore: (q = "", limit = 20, offset = 0) => http.get<ExploreResult>("/groups/explore", { q, limit, offset }),
  myMemberships: () => http.get<MyMembership[]>("/groups/memberships/mine"),
  bans: (groupId: string) => http.get<GroupBan[]>(`/groups/${enc(groupId)}/bans`),
  ban: (groupId: string, userId: string) => http.post<unknown>(`/groups/${enc(groupId)}/bans`, { user_id: userId }),
  unban: (groupId: string, userId: string) => http.del<unknown>(`/groups/${enc(groupId)}/bans/${enc(userId)}`),
};
