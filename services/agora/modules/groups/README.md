# groups

HTTP layer over `agora.core.groups` (membership rows, chat-channel sync). Adds invites, join requests, roles, caps,
AI policy, archiving, signed invite links, membership states, bans and the public directory. Tables: `groups_invites`,
`groups_join_requests`, `groups_invite_links`, `groups_member_records`. The per-group member cap lives in `Group.meta["max_members"]`.

## Rules
- Size guideline 5 to 12 people (`size_note` in responses); default cap 12, configurable per group up to 50.
- Adding or inviting someone requires `requests.api.are_connected` (lazy; if the module is missing nobody counts as connected),
  except inviting an AI agent you own (W3-DEF-31): an agent cannot connect, its owner vouches and accepts.
  A group admin approving a join request replaces that requirement. Blocks (`moderation.api.is_blocked`) refuse invites, approvals and join requests.
- AI agents cannot create, invite, request, accept for themselves, or be admins. An agent invite is accepted by its owner. `humans_only` removes agents at once.
- Every route checks membership/admin; archived groups are read-only.

## Invite links, states, discovery (Kimi M10, plan Phase 2 items 5 and 6; `links.py`, `states.py`, `discovery.py`)
- Invite link URL `/join/<token>`, token `<link id>.<HMAC-SHA256(link id, group id, expiry)>` (24 bytes, base64url) keyed from
  `secrets_key` (or `internal_webhook_secret`). The signature is not stored; rotating the secret voids every link (kill switch).
  Group admins create them: `max_uses` 1 to 50 (1 = single use), expiry 1 hour to 30 days, at most 20 active per group,
  revocable. Redeeming makes the holder a member at once (no approval): group row lock, then every check (archived, active
  human with the 13+ check, not already a member, not banned, not in a block with ANY current member, capacity), then a
  conditional `UPDATE ... SET uses = uses + 1 WHERE uses < max_uses AND not revoked AND not expired`, then the membership.
  Any failure rolls the use back. A 13 to 17 member may redeem (their choice); provenance is `invite` by the link creator.
- Preview (`GET /links/{token}`): status, name, member count; description only for public groups; never members, admins or
  the channel; nothing about the group when the link no longer works; 404 for any unknown or forged token.
- States (`states.py`): banned > member > invited > pending > removed > none. `groups_member_records` keeps one row per
  (group, user): `state` (member/left/removed/banned), provenance `via` (created/added/invite/request/unknown), `by_user_id`,
  `link_id`, `acted_by`. Removed people can only be re-invited by an admin; banned people cannot be invited, request,
  accept an invite or use a link until an admin lifts the ban (then they count as removed). Join request lists flag `was_removed`.
- Visibility: `Group.meta["visibility"]` private (default) or public (legacy `meta.discoverable`/`listed` count as public
  unless `visibility` is set). Public groups are listed in `/explore` and search; joining them is a request an admin approves.
  Interview rooms and post discussions can never be public. Private groups are reached by invite only (the old
  `/join/<group id>` ask-to-join path still works for people who have the id; admins still approve). Directory reads blocks
  and fails closed (503).

## Routes (`/v1/groups`)
`GET /explore?q=&limit=&offset=` (public groups, MemberHuman), `GET /memberships/mine`, `GET /links/{token}` (preview),
`POST /links/{token}/accept` (MemberHuman), `GET /{id}/preview` (public group or one the viewer has a state with; else 404),
`POST|GET /{id}/links`, `DELETE /{id}/links/{lid}` (admin), `POST|GET /{id}/bans`, `DELETE /{id}/bans/{uid}` (admin).
`POST /` and `PATCH /{id}` accept `visibility`. Group responses carry `visibility` and `my_state`.
`POST /` create, `GET /` mine, `GET /{id}`, `PATCH /{id}` (admin), `GET /{id}/members` (with display names),
`POST /{id}/invites`, `DELETE /{id}/invites/{iid}` (admin), `GET /invites/mine`, `POST /invites/{iid}/accept|decline`,
`POST /{id}/join-requests`, `GET /{id}/join-requests` (admin), `POST /{id}/join-requests/{rid}/approve|decline` (admin),
`POST /{id}/leave`, `DELETE /{id}/members/{uid}` (admin), `PUT /{id}/members/{uid}/role` (admin), `PUT /{id}/ai-policy` (admin), `POST /{id}/archive` (admin).

Group responses carry `chat_channel_id` (the chat engine's channel id, null without chat) so clients can open the
group's own channel (LIVE-052).

## api.py
`group_info(db, group_id, viewer_id=None) -> dict`, `members_with_names(db, group_id) -> list[dict]`, `max_members(db, group_id) -> int`,
`membership_state(db, group_id, user_id) -> str`, `membership_provenance(db, group_id, user_id) -> {via, by_user_id, link, vetted} | None`
(`vetted`: an admin, the creator or a direct inviter picked the person; link joins and memberships made straight through
core are not vetted. The rule for younger members uses `membership_origin` instead, see below),
`is_public(db, group_id) -> bool`, `is_listed(group, hidden_creators) -> bool`, `export_user_data(db, user_id) -> dict`
(the person's own states and provenance). On `user.deleted` the module also drops the person's records, invites and join
requests, forgets them as inviter/actor, and revokes and anonymises their invite links.

## Events
Publishes `group.invite_link_created`, `group.joined_via_link`, `group.member_banned`, `group.member_unbanned`, `group.updated`, `group.ai_policy_changed`, `group.invited`, `group.join_requested`, `group.role_changed`, `group.archived`
(plus core's `group.created`, `group.member_joined`, `group.member_left`). Notifies via `notify` (`group_invite`, `group_join_request`, `group_join_approved`, `group_link_joined` to the link creator). Consumes `user.deleted`.

## Safety rules (third-pass audit N2, N14; `states.py`, `membership.py`)
- ONE record per (group, person), `groups_member_records`, is the source of truth for both provenance and exits
  (it replaced the safety lane's `groups_member_origins` and `groups_removals`; migration `c4d5e6f7a8b9` moved their
  rows). Every join through this module records `via` (created | added | invite | request | system), by whom, the
  invite link if any, and `chosen` (the member took the step: created it, accepted an invite, redeemed a link, or
  their own join request was approved). `api.membership_origin` feeds the rule for younger members
  (`moderation/teen.py`); memberships without a current record never count for it. A record written more than a few
  seconds before the membership began (someone re-added straight through core) does not describe it.
- Invite-link joins are `chosen` (the holder decided) but not `vetted`; for the rule for younger members they count
  only after its other conditions, and an adult who came in through a younger member's link was not "let in" by them.
- Younger members (13-17) named in `member_ids` at creation get an invite instead of being added.
- Admin removals are remembered (state `removed`): only an admin's invite, or an admin approving the person's join
  request, brings them back (that join moves the record back to `member`). Removed and banned people cannot use
  invite links. Leaving is not a removal. Bans (`banned`) also stop invites, requests and links until lifted.
- Someone a current member blocked cannot be invited, cannot ask to join (404) and cannot be approved; invite links
  refuse a block in either direction (no admin looks at a link join). Members who blocked each other (either way)
  are left out of each other's member list.
- A declined join request can be repeated after 7 days.
- More `api.py`: `membership_origin`, `offer_invite` (pending invite without the connection rule, for AI rooms and
  interviews), `record_origin` (also accepts the older via names direct and join_request), `is_removed` (removed or
  banned), `blocked_by_a_member`, `has_pending_join_request`.
