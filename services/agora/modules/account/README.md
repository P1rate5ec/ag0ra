# account

One account everywhere: provisions the chat (Zulip) account and links the feed (Mastodon) account for each Agora user, stores the ids on `User`, and owns export, deletion and ban/unban. When a chat account is created late (after a failed first try), it is added to the channels of the groups the member already belongs to.

## Tables
`account_provisioning` (per user: `zulip_status` pending|ok|failed|skipped, `mastodon_status` not_linked|ok|skipped, short error strings, `deprovision_error`, `attempts`).
`account_privacy` (privacy checkup toggles), `account_lifecycle` (prior_status, deactivated_at, deletion_scheduled_at).
`account_feed_links` (pending feed links: single-use OAuth `state` bound to a user, sealed PKCE verifier, 10 min expiry; deleted when used or when the user is deleted).

## Feed engine link (LIVE-002, `feedlink.py`)
Feed accounts are created by Mastodon itself at the member's first sign-in through Keycloak (OIDC); Agora never creates them. New users have `mastodon_status = not_linked` until they connect:
the member's browser opens the authorize URL (Agora's registered OAuth app, PKCE S256), consents (one click with SSO), Mastodon redirects to the callback, Agora exchanges the code, calls `verify_credentials`, and stores account id (`User.mastodon_account_id`) and token (bridge `DbTokenStore`, encrypted).
The engine account's e-mail (admin API) must equal the Agora e-mail (both from Keycloak), else the token is revoked and nothing is stored (stops linking someone else's account and link CSRF). One engine account links to one Agora user.
Settings: `AGORA_MASTODON_OAUTH_CLIENT_ID/SECRET` (required in production when `AGORA_MASTODON_URL` is set), `AGORA_MASTODON_PUBLIC_URL`, `AGORA_MASTODON_OAUTH_SCOPES` (default `read write`), `AGORA_MASTODON_OAUTH_REDIRECT_URI` (default `{public_base_url}/v1/account/feed/callback`), `AGORA_FEED_LINK_DONE_URL` (optional web page to land on).

## Routes (/v1/account)
- `POST /keycloak/events`: Keycloak event webhook. Auth: `X-Agora-Secret: <AGORA_INTERNAL_WEBHOOK_SECRET>` or `Authorization: Bearer <secret>`. Body (event-listener style): `{"type":"REGISTER","userId":"<sub>","details":{"email","username"}}` creates the user (once) and publishes `user.created`; `DELETE_ACCOUNT` (or admin event `resourceType USER`, `operationType DELETE`, `resourcePath users/<sub>`) deletes. Other types ignored. The exact payload of the Keycloak listener plugin is unverified.
- `GET /me`; `POST /confirm-adult` `{confirm: true}` (human only; sets `adult_confirmed`, pending -> active, publishes `user.adult_confirmed`).
- `POST /export[?format=zip]`: JSON `{exported_at, user_id, modules: {name: data}, errors: {name: msg}, chat_messages, feed_posts, manifest}`; asks every module whose `api.py` has `export_user_data(db, user_id) -> dict`, found with `agora.main.discover_modules()`. `chat_messages` / `feed_posts` come from optional bridge methods `export_user_messages(zulip_user_id, limit)` / `account_statuses(account_id, limit)` (null when absent). `manifest {format, included, not_included (with why), export_elsewhere}`. The zip holds README.txt, manifest.json, account.json, modules/*.json, chat/messages.json, feed/posts.json (`export.py`).
- `DELETE /me`: schedules deletion 30 days out (`account_lifecycle.deletion_scheduled_at`), deactivates the account meanwhile, sends a `security.deletion_scheduled` notice (e-mailed); `?now=true` deletes at once. Deletion: status `deleted`, publishes `user.deleted {user_id}` (other modules erase their data), then email/name/orcid are scrubbed; Zulip user deactivated, Mastodon account suspended + deleted. The Keycloak `DELETE_ACCOUNT` webhook stays immediate.
- `POST /me/cancel-deletion`: clears the schedule and reactivates.
- `POST /deactivate`: status `deactivated` (prior status kept), chat user deactivated, feed account suspended, publishes `user.deactivated`. While deactivated, core auth answers 403 "account deactivated" except `GET /me`, `POST /reactivate`, `POST /me/cancel-deletion`. `POST /reactivate`: restores the status, chat and feed, cancels a scheduled deletion, publishes `user.reactivated`. `GET /me` includes `deactivated_at`, `deletion_scheduled_at`.
- `GET|PUT /privacy` `{discoverable_by_email (false), search_engine_indexing (false), show_online_status (true), read_receipts (true)}` (PUT human only; answer adds `chat_applied`): the last two go to chat through the optional bridge method `update_user_settings(zulip_user_id, {presence_enabled, send_read_receipts})`. Publishes `account.privacy_changed`.
- `GET /feed/link` -> `{linked, account_id, status}`; `POST /feed/link` (human) -> `{authorize_url, expires_in}`; `GET /feed/callback?state&code|error` (no bearer: the state names the user) -> `{linked: true, account_id}` or `{linked: false, reason}` (reasons: invalid_state, expired, denied, no_code, not_allowed, no_email, exchange_failed, account_mismatch, already_linked), or a 303 to `AGORA_FEED_LINK_DONE_URL?feed=linked|error&reason=...` when that is set.
- `POST /admin/users/{id}/ban` `{reason}` / `POST /admin/users/{id}/unban` (moderator; only admins ban admins). `POST /admin/provisioning/retry` (admin).

## api.py
`provision_user(db, user_id)`, `ban_user(db, user_id, reason="", by=None) -> bool`, `unban_user(db, user_id, by=None) -> bool`, `delete_account(db, user_id) -> bool` (immediate), `export_user_data(db, user_id) -> dict`, `privacy_prefs(db, user_id) -> dict`, `perform_due_deletions(db, now=None) -> dict`. Job: `account.perform_due_deletions` (`PERIODIC_JOBS`, hourly).

## Events
Consumes: `user.created` (provision; failures are recorded, never raised, retry via `POST /admin/provisioning/retry`), `user.banned` (deactivate Zulip + suspend Mastodon, from ANY publisher, so moderation can just publish it), `user.unbanned` (reactivate), `user.deleted`.
Publishes: `user.deactivated {user_id}`, `user.reactivated {user_id}`, `account.deletion_scheduled {user_id, at}`, `account.privacy_changed {user_id, ...flags}`, `account.feed_linked {user_id, account_id}`, `user.banned {user_id, reason, by}`, `user.unbanned {user_id, by}`, `user.deleted {user_id}`, `user.created` (from Keycloak REGISTER), `user.adult_confirmed`.

## Notes
Agents (`is_agent`) are never given Zulip/Mastodon accounts (they use bots) and cannot start a feed link. The Mastodon username is the member's Keycloak username (Mastodon derives it at first SSO sign-in). Unban uses `reactivate_user`/`unsuspend_account` if the bridge has them (real bridges do, fakes do not; core protocol lacks them).
