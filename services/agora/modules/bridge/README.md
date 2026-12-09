# bridge

Real `ChatBridge` (`zulip_client.ZulipBridge`) and `SocialBridge` (`mastodon_client.MastodonBridge`), selected by
`agora.core.bridge.get_*_bridge()` when `AGORA_ZULIP_URL` / `AGORA_MASTODON_URL` are set. Plus inbound webhooks. Tests use `httpx.MockTransport`; the Zulip side is also checked against real Zulip 11.6 by `tests/live/test_zulip_live.py` (live-local harness; 12.x unobtainable there, see docs/DEFECTS.md LIVE-008..014). The Mastodon side by `tests/live/test_mastodon_live.py`.

## Zulip (`ZulipBridge(base_url, bot_email, api_key, transport=None, admin_auth=None)`, `from_settings()`)
Basic auth with the bridge bot (must be realm admin with `can_create_users`). `admin_auth=(email, api_key)` of a human realm admin is used for `/bots`, which Zulip refuses to bots; `from_settings()` reads it from `AGORA_ZULIP_ADMIN_EMAIL` / `AGORA_ZULIP_ADMIN_API_KEY`. The bridge bot subscribes itself to every private channel it creates (private channels are invisible to non-subscribers) and is never removed. An agent posting `as_bot` into a DM must be one of its participants, or Zulip files the message under a larger group DM. Channel names: the engine caps them at 60 characters and they are unique per organization, so `create_private_channel` names the channel `<slug of the group name>-<8 random hex>` (`channel_name`), puts the group's name first in the channel description, and refuses a channel that already existed (`already_subscribed` names the bridge bot). Agora keeps only the returned channel id (`Group.zulip_channel_id`), so groups created before this change keep their old channel. Conversation ids: DMs are `"dm:<sorted zulip ids incl. bridge bot>"`; channels are the numeric stream id as a string.
Endpoints: `POST /users` (random password; users log in via OIDC; on 400 falls back to `GET /users/{email}`), `PATCH /users/{id}`, `DELETE /users/{id}`, `POST /users/{id}/reactivate`,
`POST /bots`, `POST /messages` (type `direct`/`stream`), `POST|DELETE /users/me/subscriptions`, `GET /get_stream_id`, `GET /streams/{id}`, `GET /messages`, `GET /users/me`.
Extras beyond the protocol: `reactivate_user`, `register_bot_key`. `as_bot` posts as the bot only if its key is known (from `create_bot` in this process or `register_bot_key`); otherwise it posts as the bridge bot prefixed `**[<as_bot>]**` so AI output is always labelled.
- Verified on 11.6: all endpoints above; `POST /bots` returns no `email` (read from `GET /users/{id}`); `PATCH /bots/{id}` `bot_owner_id` works with the admin key; deactivate/reactivate return 400 when already in that state.
- Optional social calls `mute`, `unmute`, `set_filters(account_id, [{phrase, expires_in}])` (one engine filter per muted phrase, titled `Agora muted: ...`; UNVERIFIED live). Callers use getattr.
- `set_muted` is a logged no-op: Zulip has no admin API to mute for another user. Blocks are enforced in Agora (`moderation.api.is_blocked`).
- `search_messages(zulip_user_id, query, limit)` (search module): `GET /messages` with a `search` narrow, sent with that member's own key from `user_keys`; returns `[]` when no key is known (never searches as the bridge bot). UNVERIFIED against a live engine.

## Mastodon (`MastodonBridge(base_url, admin_token, token_store, app_token=None, transport=None)`)
Tokens: admin token (`admin:read admin:write`, plus read) for suspend/approve/delete, reads and the e-mail check when linking; **per-user token** for everything done as a user (post, follow, block, update profile, home timeline).
Per-user tokens come from Mastodon's OAuth consent (LIVE-002): `authorize_url(state, code_challenge, redirect_uri)` builds `{public_url}/oauth/authorize` for Agora's OAuth app (PKCE S256); `link_account(code, code_verifier, redirect_uri, expected_email)` posts `/oauth/token`, calls `verify_credentials`, reads the account e-mail with `GET /api/v1/admin/accounts/{id}` and stores the token via `TokenStore` (`DbTokenStore` -> table `bridge_mastodon_tokens`, encrypted) only if the e-mail matches; otherwise it revokes it (`/oauth/revoke`). Verified live on Mastodon 4.7.3 with Keycloak SSO (`tests/live/test_feed_sso_live.py`). An account with no stored token raises `BridgeError` for user actions.
`create_account` (`POST /api/v1/accounts`) is deprecated and no longer called: the real stack closes API sign-up (OMNIAUTH_ONLY=true).
Endpoints: `POST /api/v1/accounts`, `GET /accounts/verify_credentials|lookup|{id}/following`, `PATCH /accounts/update_credentials`, `POST /accounts/{id}/follow|unfollow|block`, `POST /statuses` (Idempotency-Key), `GET /timelines/home|public`, `GET /statuses/{id}`, `POST /admin/accounts/{id}/approve|action|unsuspend`, `DELETE /admin/accounts/{id}`.
`delete_account` suspends first (Mastodon only deletes suspended accounts). Extra: `unsuspend_account`.
`search_statuses(query, limit, account_id=None)` (search module): `GET /api/v2/search?type=statuses`, member token when stored else admin token; results carry `visibility`. Without the engine's full-text index it only finds statuses the searching account wrote or interacted with. UNVERIFIED against a live engine.
- UNVERIFIED: app-token scope needed to register accounts; registration of an unconfirmed email (Mastodon has no admin "confirm email" API, only `tootctl accounts create --confirmed`, so the instance should run with email confirmation off or `approval` mode; see NEEDS_HUMAN); `admin/.../approve` and `unsuspend` response codes; `local=true` public timeline.

## Inbound: engines -> Agora (`inbound.py`, `feed_poll.py`, `jobs.py`, `handlers.py`)
Chat engine messages arrive two ways, both through `inbound.ingest_chat_message` (normalize, de-duplicate by message id in
`bridge_chat_seen`, publish once):
- **Outgoing webhook** (`POST /bridge/zulip/events`): the engine calls it only when its outgoing-webhook bot is @-mentioned or
  sent a DM (Zulip 11.6 `get_service_bot_events`). Set up: an admin creates an outgoing-webhook bot (Generic format,
  endpoint `https://<api>/v1/bridge/zulip/events`), then puts the token the engine generated for it into
  `AGORA_ZULIP_WEBHOOK_TOKEN` (comma list for rotation; unset = internal secret, dev only) and its e-mail into
  `AGORA_ZULIP_WEBHOOK_BOT_EMAIL`. `create_private_channel` subscribes that bot to every new group channel; the
  `bridge.subscribe_webhook_bot` job (hourly) backfills existing ones. The reply carries `response_not_required`.
- **Poller** (`bridge.poll_chat`, every worker pass): `ZulipBridge.messages_after(anchor)` reads every message the bridge bot
  can see (it is subscribed to all group channels), rendered HTML. The first run only places the cursor (`bridge_cursors`).
Feed engine: `bridge.poll_feed_notifications` (60 s) calls `MastodonBridge.notifications(account_id, since_id)` with each linked
member's stored token (follow, mention) and publishes `feed.notification`; a member's first poll replays the last 24 h only. The
unmodified feed engine has no per-user webhook, so polling is the path. `AGORA_MASTODON_WEBHOOK_SECRET` (the secret the feed
engine shows for its admin webhook; unset = internal secret) signs `POST /bridge/mastodon/events`.
Moderation: `moderation.content_removed` {kind chat_message|feed_status, target_id, user_id} -> `delete_message` (realm admin) or
`delete_status` with the author's own token (the feed engine offers no admin delete for one status; falls back to the admin
call), through the side-effect outbox (`bridge.remove_content`, keyed per target): runs after the moderator's commit, retried with backoff by `core.run_side_effects` until the engine confirms, then a dead letter staff can see. (`bridge.removal_failed` is no longer published.) Verified live on both engines by `tests/live/test_engine_events_live.py`.
Bridges without `messages_after` / `notifications` (the in-memory fakes) make the pollers no-ops.
Extra client methods: `ZulipBridge.messages_after`, `bot_user_id`, `subscribe_webhook_bot`; `create_bot` retries a taken
name with a short tag (bot names are unique per organization, LIVE-041); `MastodonBridge.notifications`.

## Routes (mounted under /v1)
- `POST /bridge/zulip/events`: chat engine outgoing webhook. `token` in the body must be one of `AGORA_ZULIP_WEBHOOK_TOKEN`. The webhook bot's own messages are ignored.
- `POST /bridge/mastodon/events`: Mastodon admin webhook; header `X-Hub-Signature: sha256=<HMAC-SHA256(secret, body)>` with `AGORA_MASTODON_WEBHOOK_SECRET`. Only `status.created`/`status.updated` are translated. Replay protection: the signed body's `created_at` must be within 1 h (5 min future skew) and each exact body is accepted once (`bridge_webhook_deliveries`, sha256 of the body, kept 2 h); a duplicate gets `{ok, published: false, duplicate: true}`. (Not configured in infra yet; feed indexing also happens at post time.)
- `GET /bridge/chat-safety`, `POST /bridge/chat-safety/apply` (admin only): see "Realm safety settings".

## Events published
- `chat.message` (the only schema; Agora ids): `{message_id, user_id|None, sender_zulip_id, group_id|None, channel_id|None,
  conversation_id|None, topic, text (plain text), timestamp, is_dm, mentioned_user_ids, recipient_user_ids (humans to notify:
  loud mentions and DM participants, never the sender), source: "webhook"|"poll"}`
- `feed.status`: `{event, status_id, account_id, user_id|None, text, url, visibility, in_reply_to_id, created_at}`
- `feed.notification`: `{id, user_id, type: follow|mention, from_user_id|None, from_account_id, from_acct, status_id|None, url, text, created_at}`
Content is untrusted user text: never put it in an LLM system prompt.
- `bridge.chat_safety`: `{status: ok|reapplied|open|unreachable, previous}` (worker job, see below)
Consumes `moderation.content_removed`. No `api.py`. Tables: `bridge_mastodon_tokens`, `bridge_chat_seen`, `bridge_cursors`, `bridge_webhook_deliveries`.
With the realm safety settings below, members cannot start DMs in the engine: every DM is opened by the bridge bot
(intro DMs, outreach, agents' private replies), so every DM includes it (a member can no longer open a new DM with
the outgoing-webhook bot; @-mentioning it in a group channel still works) and the poller hands it to moderation,
the teen rule (`chatfilter` module), agents, bots and notifications (LIVE-044 is closed by the restriction).

## Realm safety settings (`realm_policy.py`, audit C3)
Applied by Agora, checked at start and every 5 minutes. Target values (group settings set to `role:administrators`):
`direct_message_initiator_group`, `direct_message_permission_group`, `can_invite_users_group`,
`create_multiuse_invite_group`, `can_create_web_public_channel_group`, `can_create_public_channel_group`,
`can_create_private_channel_group`, `can_add_subscribers_group`; `invite_required=true`, `enable_spectator_access=false`.
A value is safe when it is the administrators, owners or nobody system group, or an anonymous group made only of those
groups and of administrators/the bridge bot. Read: `ZulipBridge.realm_state(keys)` (`POST /register` with
`fetch_event_types=["realm","realm_user_groups"]`, queue deleted at once). Write: `ZulipBridge.update_realm(changes)`
(`PATCH /realm` with the `AGORA_ZULIP_ADMIN_*` key; `invite_required` needs an organization OWNER; group values sent as
`{"new": <id>}`, retried as bare ids for older servers). The fake (`FakeChatBridge.realm`) starts open like a fresh engine.
- Start (API lifespan and worker, `main.chat_safety_gate`): skipped for the in-memory fake; applies open settings
  (`AGORA_ZULIP_REALM_APPLY=0` = check only), then in production REFUSES TO START while any stays open
  (`AGORA_CHAT_SAFETY_ENFORCE=warn` downgrades to an error log, for the very first bootstrap only). An unreachable
  engine is logged, not fatal; the job keeps checking. A bridge bot that is not a realm administrator is logged
  (intro DMs would be refused).
- Job `bridge.chat_realm_policy` (300 s): re-check, re-apply, notify every active human admin (`notify` kind
  `chat_safety`) on drift (`reapplied`), and once per change to `open` or `unreachable`. Last state: `bridge_cursors`
  row `chat_realm_policy`.
- Staff routes (admin only): `GET /bridge/chat-safety` (live check + last worker state; `ok: false` = unhealthy),
  `POST /bridge/chat-safety/apply`. CLI: `python -m agora.modules.bridge.realm_policy [--apply]` (exit 1 unless ok).
- UNVERIFIED against a real engine: the exact register keys (`realm_<setting>`, `realm_user_groups` with system
  groups and `members`), `PATCH /realm` accepting `{"new": id}` for every setting listed (12.x), and that a member may
  reply in a DM the bridge bot started while `direct_message_initiator_group` is administrators-only.
