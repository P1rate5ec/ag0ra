# security

Account security for every member: status of password, authenticator app (TOTP), security keys, passkeys and
recovery codes (GitHub-style one-time codes, kept by the sign-in service), signed-in devices with "sign out" per device
and "sign out everywhere", setup links into the sign-in service, sign-in alerts and a security checkup.

Passwords, codes and keys never touch Agora: they live in Keycloak. Agora reads which credential types exist (type and
created date only) and the member's sessions through the admin REST API, and starts setup with Keycloak's
application-initiated actions (`kc_action`). Realm changes: `infra/keycloak/CHANGES-security.md`.

## Settings (read in `keycloak.py`, not core config)
`AGORA_KEYCLOAK_ADMIN_URL` (server base, e.g. `http://keycloak:8080`; unset = `FakeKeycloakAdmin`),
`AGORA_KEYCLOAK_ADMIN_REALM` (default `agora`), `AGORA_KEYCLOAK_ADMIN_CLIENT_ID` (default `agora-security`),
`AGORA_KEYCLOAK_ADMIN_CLIENT_SECRET`. `AGORA_SECURITY_WEB_CLIENT_ID` (default `agora-web`) and `AGORA_WEB_URL`
(via `core.meetings.web_url`) build setup links; the issuer is `AGORA_OIDC_ISSUER`.

## Tables
`security_login_fingerprints`: per user, keyed hash of (browser family, OS, hashed IP prefix), coarse label such as
"Firefox on Linux", first/last seen, count. Never a raw IP or user agent. Pruned after 180 days without use.

## Routes (`/v1/security`, all `MemberHuman`: humans past the age check; AI agents get 403)
- `GET /overview` -> `{password, password_set_at, authenticator_app, security_keys, passkeys, recovery_codes,
  recovery_codes_left (int|null), two_factor, sessions_count, login_alerts, checkup: [{key, done, title, action}]}`.
  Checkup keys: password (only when one is set), two_factor, recovery_codes (not done when <= 3 left), passkey,
  sessions (not done above 5), login_alerts. `action` is a setup method, `"sessions"` or null.
- `GET /sessions` -> `{items: [{id, device, started_at, last_active_at, current}]}` newest activity first. `device` is
  built from the apps used in the session ("Agora on the web · Chat"); `current` from the caller's token `sid`. No IPs.
- `DELETE /sessions/{id}` -> `{ended: true}`; 404 when the session is not the caller's.
- `POST /sign-out-everywhere` -> `{ended: <count|null>, sign_in: "queued"|"no_sign_in_account", revoked: {ai_connections,
  agent_tokens, push_devices}, chat, feed}` (third-pass N6, `signout.py`): all Keycloak sessions (logout through the side-effect
  outbox `security.keycloak_logout_all`, retried while Keycloak is down; `ended` is null then), every Connect-your-AI grant and
  agt_ token, every push registration. `chat`/`feed`: `queued` when the bridge offers `end_user_sessions` /
  `revoke_user_tokens` (outbox `security.engine_signout`), else `not_supported` (the engines have no such admin call today),
  `no_account` when there is none. Never claims more than it did.
- `GET /setup/{totp|passkey|recovery-codes|password}` -> `{method, action, url}`; action is `CONFIGURE_TOTP`,
  `webauthn-register-passwordless`, `CONFIGURE_RECOVERY_AUTHN_CODES` or `UPDATE_PASSWORD`. The URL has no PKCE values:
  the web app adds `kc_action` to its own PKCE sign-in request (see `web/src/components/security/`).
- `GET /known-devices` -> `{items: [{device, first_seen, last_seen}]}`.
- 503 "Sign-in settings are unavailable right now..." when Keycloak cannot be reached.

## api.py
- `security_summary(db, user_id) -> {available, two_factor, passkeys, recovery_codes, sessions_count, open_items}`
  (never raises when sign-in is down: `available: false`).
- `export_user_data(db, user_id) -> {known_sign_in_devices: [...]}` (account export).
- `prune_fingerprints(db, now=None) -> int`; `poll_keycloak_events(db, now=None)`; `mark_webhook_ok(db)` (account calls it
  after a verified webhook). `PERIODIC_JOBS`: `security.prune_fingerprints` (daily), `security.poll_keycloak_events` (60 s).

## Events
Consumes `account.keycloak_event` (published by account's Keycloak webhook for user events it does not handle itself;
payload `{user_id, type, time, client_id, browser, os, ip_prefix_hash, credential_type}`):
- `LOGIN`: unknown fingerprint for a member who already has one -> `notify(kind="security.new_login")` with the coarse
  device label and a "wasn't you?" hint, `data.link = "/settings#security"`; also publishes `security.new_login {user_id}`.
  The very first sign-in is not alerted.
- `UPDATE_PASSWORD`, `RESET_PASSWORD`, `UPDATE_TOTP`, `REMOVE_TOTP`, `UPDATE_CREDENTIAL`, `REMOVE_CREDENTIAL` ->
  `notify(kind="security.credential_changed")`.
Consumes `user.deleted` (drops fingerprints). Publishes `security.session_ended {user_id, scope: one|all}`.

## Unverified / limits
- Never run against a real Keycloak. Admin API paths and shapes are from the Keycloak docs; recovery codes left
  (`credentialData.remainingCodes`) is read if present, else null.
- Keycloak's admin session list has no browser/OS, so device names come from the client apps in the session.
- Sign-in alerts (third-pass N16, `eventfeed.py`): the worker polls Keycloak's stored user events through the admin API
  (needs realm-management view-events; docs/NEEDS_HUMAN.md) and hands each to account.api.handle_keycloak_event; a webhook
  listener still works too. Table `security_event_feeds` (source poll|webhook, cursor_ms, seen_ids, last_ok_at, last_error).
  `login_alerts` and the checkup item are true only while a feed worked recently (poll 15 min, webhook 30 days). Keycloak's
  standard events carry no user agent, so the label is often just "an unrecognised browser" unless the listener adds one;
  the IP prefix still separates places.
