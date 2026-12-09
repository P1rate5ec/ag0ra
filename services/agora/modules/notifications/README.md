# notifications

One inbox and one push relay for Agora. Stores in-app notifications, honours per-user preferences, sends push via APNs/FCM.

## Flow
`agora.core.notify.notify(...)` publishes `notify` -> `handlers.on_notify` -> `service.deliver`: stores a `notifications_items` row
(if `in_app` on for the kind) and queues a `notifications_outbox` row (if `push` on; deferred to the end of the user's quiet hours).
`process_outbox(db)` (job, every minute) sends due rows, and due e-mails. Each push/e-mail row is claimed before sending (`claim.py`: conditional UPDATE to `sending` with a 5-minute lease, `FOR UPDATE SKIP LOCKED` on Postgres, owner-checked finish, commit per row inside the worker), so parallel workers and the test send never send one row twice; a crashed sender's row is recovered after the lease, and every delivery carries the row id as idempotency key (APNs `apns-collapse-id`, FCM `collapse_key`/tag, Web Push `Topic`, stable e-mail `Message-ID`). `(user_id, ref)` is unique on `notifications_items` (concurrent duplicates become no-ops).
Pause all (`paused_until`) skips push and the e-mail digest while it lasts (in-app items still collect). `security.*` kinds ignore
pause and quiet hours and are also e-mailed at once (when the member has an e-mail address). Transient errors retry with exponential backoff (30s x 2^n, 6 attempts,
only to the devices that still failed); `unregistered` responses delete the device token.

## Routes (`/v1/notifications`, all need auth, scoped to the caller)
- `GET /` merged list `{items, unread_count, next_cursor, next_before}` ordered by (created_at, id) desc; query `unread_only`, `limit`, `cursor` (opaque keyset cursor = `next_cursor`), `before` (accepts the same cursor, which `next_before` now carries, or a legacy ISO time)
- `GET /unread-count`, `POST /{id}/read`, `POST /read-all`
- `GET|PUT /preferences`: `{kinds: {"<kind or prefix or *>": {in_app, push, email_digest}}, quiet_start "HH:MM", quiet_end, timezone, push_include_body, clear_quiet}`.
  Most specific kind wins (`chat.message` > `chat` > `*`). Defaults: in_app on, push on, email_digest off.
  Also returns `paused_until` (ISO or null), `paused_indefinitely`, `email_include_body`, `email_opt_out` (PUT accepts the last two).
- `POST /pause {duration: 1h|8h|24h|forever|off}`, `DELETE /pause` (resume); answer = preferences.
- `GET /controls` preferences + `email {address, digest_kinds, digest_on, opted_out}` + `webpush {configured, subscriptions}`.
- `POST /test` the member's own test notification, pushed at once (ignores pause/quiet) -> `{devices, sent}`.
- `GET /webpush/public-key` (no auth) -> `{public_key, configured}`; `POST /webpush/subscriptions {endpoint, keys: {p256dh, auth}}`
  (browser PushSubscription.toJSON(); endpoint must be https on a known push service: FCM, Mozilla, Windows, Apple, plus
  `AGORA_WEBPUSH_ALLOWED_HOSTS`); `DELETE /webpush/subscriptions?endpoint=`. Stored in the devices table, platform "web".
- `GET|POST /unsubscribe?token=` (no auth; signed token, no expiry, CASL/RFC 8058 one-click): sets `email_opt_out` (no digests;
  security notices still go out). Plain-text answer.
- `POST /devices {platform: ios|android|web, token, app_version}`, `DELETE /devices?token=` (tokens unique; re-registering moves it; web
  tokens are validated as subscriptions like above)
- `POST /relay/zulip` Zulip push bouncer shape (see below)

## api.py
`unread_count(db, user_id) -> int`, `export_user_data(db, user_id) -> dict`, `process_outbox(db) -> dict` (stats; push + e-mail),
`send_digests(db, now=None) -> dict`. Jobs: `notifications.process_outbox` (registry, every minute) and
`notifications.email_digest` (`PERIODIC_JOBS` in api.py, hourly; one digest per member per ~day).

## E-mail (`emailer.py`, `mail.py`)
`EmailSender` client: `SmtpEmailSender` (smtplib, STARTTLS, login when a user is set) when `AGORA_SMTP_HOST` is set, else
`FakeEmailSender` (records). Env: `AGORA_SMTP_HOST`, `AGORA_SMTP_PORT` (587), `AGORA_SMTP_USER`, `AGORA_SMTP_PASSWORD`,
`AGORA_SMTP_FROM`. Queue table `notifications_email_outbox` (address looked up at send time, never stored); retries 60s x 2^n,
6 attempts. Plain text, Agora footer, unsubscribe link in the body and `List-Unsubscribe`/`List-Unsubscribe-Post` headers.
Digest: unread, non-security items since the last digest whose kind has `email_digest` on; titles only unless `email_include_body`.

## Events
Consumes: `notify`; `chat.message` {message_id, user_id (sender), recipient_user_ids, text, ...} -> kind `chat.message`, de-duplicated by
message_id, skips the sender and blocked pairs (`moderation.api.is_blocked`, lazy); `feed.notification` {user_id, type, id, from_user_id?, title?, text?}
-> kind `feed.<type>` (produced by the bridge's `poll_feed_notifications` job for follows and mentions; verified live
on Mastodon 4.7.3 by `tests/live/test_engine_events_live.py`); `user.deleted` -> purges all rows. Publishes nothing.

## Push providers (`providers.py`)
Fake (default; records messages), `APNsProvider` (ES256 JWT, HTTP/2, injectable transport; JWT tested with a generated key),
`FCMProvider` (HTTP v1, service-account RS256 assertion -> OAuth token, cached), `WebPushProvider` (`webpush.py`: VAPID ES256 JWT,
RFC 8291 aes128gcm encryption with `cryptography`, tested by decrypting as a browser would; payload `{title, body, kind, item_id}`,
body generic unless `push_include_body`). Web push env: `AGORA_WEBPUSH_VAPID_PRIVATE_KEY` (base64url scalar or PEM),
`AGORA_WEBPUSH_VAPID_PUBLIC_KEY` (optional, derived), `AGORA_WEBPUSH_SUBJECT`; unset = fake.
Config (env): `AGORA_APNS_KEY_PATH`, `AGORA_APNS_KEY_ID`, `AGORA_APNS_TEAM_ID`, `AGORA_APNS_TOPIC`, `AGORA_APNS_SANDBOX=1`,
`AGORA_FCM_SERVICE_ACCOUNT` (path to JSON), `AGORA_ZULIP_RELAY_SECRET`. The real HTTP/2 transport needs `pip install httpx[http2]` (not installed here).
Privacy: push carries title + `kind` + `item_id` only; body only if the user sets `push_include_body`.

## Zulip push bouncer compatibility (partly UNVERIFIED)
A self-hosted Zulip server with a push bouncer configured POSTs to the bouncer's `/api/v1/remotes/push/notify` with HTTP basic auth
(server uuid : api key) and a JSON body listing device tokens plus `apns_payload` / `gcm_payload`. `POST /relay/zulip` implements that
from memory of Zulip's docs: auth by `Authorization: Basic uuid:secret` or `X-Agora-Relay-Secret` equal to `AGORA_ZULIP_RELAY_SECRET`
(503 if unset), fields `apple_devices`, `android_devices`, `apns_payload`, `gcm_payload`; response lists `deleted_devices`.
NOT confirmed against a running Zulip: exact field names, the server registration endpoints (`/remotes/server/register`),
the token registration (`/remotes/push/register`), newer E2EE push device registration (Zulip 11+), and the Flutter app's expectations.
Also the forked app must register its tokens with Zulip so Zulip knows them. Needs real Apple/Google keys (docs/NEEDS_HUMAN.md).

## Stubbed
Real network transports untested (SMTP server, browser push services).

## Lock-screen privacy (third-pass audit N12, `pushprivacy.py`)
- Push title is generic by default ("New message on Agora", "New activity on Agora", "New notification on Agora"); no
  body. The member's `push_include_body` setting ("Show previews") sends the real title and body. The member's own test
  notification keeps its fixed title.
- Chat notifications store no message text (reference only). Job `notifications.prune_items` (daily): deletes items older
  than 180 days and clears chat text stored before this change.
- Chat-engine relay: the iOS `aps.alert` is replaced by a generic line unless the device's member allows previews
  (Android payloads are app-rendered data; content is already redacted by the engine setting).
