# groups

HTTP layer over `agora.core.groups` (membership rows, chat-channel sync). Adds invites, join requests, roles, caps,
AI policy and archiving. Tables: `groups_invites`, `groups_join_requests`. The per-group member cap lives in `Group.meta["max_members"]`.

## Rules
- Size guideline 5 to 12 people (`size_note` in responses); default cap 12, configurable per group up to 50.
- Adding or inviting someone requires `requests.api.are_connected` (lazy; if the module is missing nobody counts as connected),
  except inviting an AI agent you own (W3-DEF-31): an agent cannot connect, its owner vouches and accepts.
  A group admin approving a join request replaces that requirement. Blocks (`moderation.api.is_blocked`) refuse invites, approvals and join requests.
- AI agents cannot create, invite, request, accept for themselves, or be admins. An agent invite is accepted by its owner. `humans_only` removes agents at once.
- Every route checks membership/admin; archived groups are read-only.

## Routes (`/v1/groups`)
`POST /` create, `GET /` mine, `GET /{id}`, `PATCH /{id}` (admin), `GET /{id}/members` (with display names),
`POST /{id}/invites`, `DELETE /{id}/invites/{iid}` (admin), `GET /invites/mine`, `POST /invites/{iid}/accept|decline`,
`POST /{id}/join-requests`, `GET /{id}/join-requests` (admin), `POST /{id}/join-requests/{rid}/approve|decline` (admin),
`POST /{id}/leave`, `DELETE /{id}/members/{uid}` (admin), `PUT /{id}/members/{uid}/role` (admin), `PUT /{id}/ai-policy` (admin), `POST /{id}/archive` (admin).

Group responses carry `chat_channel_id` (the chat engine's channel id, null without chat) so clients can open the
group's own channel (LIVE-052).

## api.py
`group_info(db, group_id, viewer_id=None) -> dict`, `members_with_names(db, group_id) -> list[dict]`, `max_members(db, group_id) -> int`.

## Events
Publishes `group.updated`, `group.ai_policy_changed`, `group.invited`, `group.join_requested`, `group.role_changed`, `group.archived`
(plus core's `group.created`, `group.member_joined`, `group.member_left`). Notifies via `notify` (`group_invite`, `group_join_request`, `group_join_approved`). Consumes nothing.
