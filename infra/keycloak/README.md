# Keycloak realm `agora`

Imported on start (`start --import-realm`, file mounted at `/opt/keycloak/data/import/`). Keycloak substitutes
`${VAR}` placeholders from container env at import (https://www.keycloak.org/server/importExport#_using_environment_variables_within_the_realm_configuration_files).
Import only runs when the realm does not exist yet; later changes go through the admin console or a re-import into a fresh DB.

| Client | Type | Notes |
|---|---|---|
| `agora-api` | bearer-only | Audience of access tokens (`agora-api-audience` scope adds it). API validates `iss`, `aud`, RS256 via JWKS. |
| `agora-web` | public, PKCE S256 | Redirects `https://app.<DOMAIN>/*` only. No `localhost` redirect in this file (third-pass audit A9): a local web dev server against a real realm adds its own redirect through the admin API, as `scripts/live_web.sh` does. |
| `agora-mobile` | public, PKCE S256 | Redirect `org.agora.app:/oauth2redirect` (assumed scheme, change with the Flutter app id). |
| `zulip`, `mastodon` | confidential | Secrets `KC_ZULIP_CLIENT_SECRET`, `KC_MASTODON_CLIENT_SECRET`. |

Identity providers: ORCID (OIDC, endpoints from https://info.orcid.org/documentation/api-tutorials/api-tutorial-get-and-authenticate-an-orcid-id/
[UNVERIFIED: endpoint URLs written from memory]), Google, Apple. Client ids/secrets are placeholders until a human registers
the apps. Apple's secret is a signed JWT that must be regenerated at least every 6 months.

**No e-mail trust for account linking (third-pass audit A9).** All three providers have `trustEmail: false`: an e-mail
address claimed by Google, Apple or ORCID is not taken as verified, so the first broker login cannot attach an
outside sign-in to an existing Agora account on the e-mail alone; the member confirms the link (password or the
verification mail). Sign-in with Google/Apple keeps working. Running servers: Identity providers -> google/apple ->
"Trust Email" off (admin API: `PUT /admin/realms/agora/identity-provider/instances/<alias>` with `trustEmail:false`);
`deploy/test-server/bootstrap.sh` does it on the test server.

**ORCID claim.** ORCID's OIDC `sub` is the ORCID iD. The `orcid-id-claim` IdP mapper copies it to the user attribute
`orcid`; the `orcid` client scope (default on web/mobile) puts it in access tokens as claim `orcid`, which
`agora.core.auth` reads. Users who sign up with email only have no `orcid` claim until they link ORCID.
ORCID's sandbox uses `sandbox.orcid.org`; swap the URLs for testing.

**Email + password** is on with `verifyEmail=true`, password length 12, brute-force protection. SMTP comes from `.env`.

**Roles** `admin`, `moderator` are realm roles, delivered in `realm_access.roles` (what `get_principal` reads).

**Events webhook.** The API exposes `POST /v1/account/keycloak/events`. Stock Keycloak has no webhook listener. Options:
install a community event-listener SPI (jar in `/opt/keycloak/providers`, e.g. keycloak-webhook; evaluate its licence and
maintenance first, [UNVERIFIED] not checked) configured with the target URL, then add its provider id to
`eventsListeners` in the realm. The API accepts only calls signed with `AGORA_KEYCLOAK_WEBHOOK_SECRET` (its own key,
not the internal secret; audit M14): headers `X-Agora-Timestamp: <unix seconds>` and
`X-Agora-Signature: sha256=<hex HMAC-SHA256(key, "<timestamp>." + raw body)>`, at most 5 minutes old; optional
source allow-list `AGORA_KEYCLOAK_WEBHOOK_ALLOWED_IPS`. A listener that cannot sign this way needs a small relay that
does (reference: `services/agora/modules/account/webhook.py` `sign`). Until then, the API creates a user on first valid token
(`get_principal`), so the webhook is an optimisation for deletes/email changes, not required for login.

## Engine gate: only Agora members reach the chat and feed engines (third-pass N1)

Sign-up stays open (`registrationAllowed: true`): people register here, then pass Agora's own age check in the app.
The chat (`zulip`) and feed (`mastodon`) clients are gated: their sign-in ends with **access denied** for anyone
without the realm role **`agora-member`**. Neither engine can restrict OIDC sign-in by claim or role itself
(checked in the Mastodon configuration docs, 2026-12-07), so the gate lives in Keycloak.

- **Who gets the role.** Only the Agora API, through its admin client (`agora-security`), after the age check passed
  and while the account is active (`services/agora/modules/account/membership.py`). It is removed on ban (plus
  sign-out of every session), deactivation and an age-check reset; account erasure deletes the identity. The job
  `account.reconcile_member_roles` backfills existing members on its first run and re-queues failed grants.
  It is never a default role. The engines' admin/owner accounts need it too (grant it by hand to their Keycloak users).
- **Which clients.** The gate's condition is `conditional-client-scope` on `web-origins` with `negate=true`: a client
  WITHOUT the `web-origins` default scope is an engine client. Every Agora front door (`agora-web`, `agora-mobile`,
  `agora-admin`) has it; `zulip` and `mastodon` do not. A new interactive client without `web-origins` is gated too
  (fails closed). A dedicated client scope would be clearer, but a realm import that lists any `clientScopes` stops
  Keycloak from creating its default scopes, so this file uses the built-in one. `services/tests/account/
  test_engine_gate_config.py` pins this.
- **Every way in ends with the gate** (one `agora-engine-gate <where>` subflow each: client condition, role
  condition with `negate=true`, `deny-access-authenticator`):
  browser flow `agora-browser` (its old three alternatives moved into the REQUIRED subflow `agora-browser sign-in`, so
  the gate also runs after an existing session cookie); registration `agora-registration` (copy of the built-in);
  reset credentials `agora-reset-credentials` (copy of the built-in; gate last, so it reveals nothing); and the
  post-broker flow `agora-post-broker` on ORCID, Google and Apple (the browser flow does not run after a broker login).
- **Backstops in Agora**: bans and erasure also find feed accounts the member never linked (exact e-mail); the job
  `account.sweep_feed_orphans` suspends every feed account without an eligible member (`AGORA_FEED_ORPHAN_SWEEP` =
  `suspend` default | `report` | `off`; `AGORA_FEED_SWEEP_KEEP` = comma-separated usernames to leave alone, e.g. the
  bridge's admin user; staff accounts are skipped). Caddy answers 404 to WebFinger/host-meta/nodeinfo and to the
  instance API without a session (`infra/caddy/Caddyfile`, `social.` block).

**UNVERIFIED live**: none of this ran against a real Keycloak 26.8. Provider ids and config keys were checked against
the Keycloak 26.8 javadoc constants (`conditional-client-scope`/`client_scope`/`negate`, `conditional-user-role`/
`condUserRole`/`negate`, `deny-access-authenticator`); the copies of the built-in registration and reset flows were
written from memory of 26.x. Before launch, on the test server, sign in with a persona per path (password, existing
session, Google/ORCID, new registration, password reset) for: a member with the role (chat and feed open), a refused
under-13 and a self-registered stranger (both denied on chat and feed, Agora web still works), and a banned member.

**Running servers.** Import only runs on an empty realm. The test server should re-import (fresh Keycloak DB, then
`deploy/test-server/security-realm.sh` and the test accounts). On a server that must keep its users, apply by hand in
the admin console: create the role; build the `agora-engine-gate` subflows and flows as in this file (Authentication >
Flows; `Duplicate` the built-in registration and reset flows and add the gate subflow last); bind them (realm flows,
each identity provider's "Post login flow"); add `web-origins` to `agora-mobile`'s default scopes. Then run the API
job once so existing members get the role BEFORE the browser binding changes, or members are locked out of chat/feed.
The `agora-security` service account needs `manage-users` + `view-users` (already) to map realm roles
[UNVERIFIED: if Keycloak answers 403, add `view-realm`].
