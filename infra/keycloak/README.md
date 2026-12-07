# Keycloak realm `agora`

Imported on start (`start --import-realm`, file mounted at `/opt/keycloak/data/import/`). Keycloak substitutes
`${VAR}` placeholders from container env at import (https://www.keycloak.org/server/importExport#_using_environment_variables_within_the_realm_configuration_files).
Import only runs when the realm does not exist yet; later changes go through the admin console or a re-import into a fresh DB.

| Client | Type | Notes |
|---|---|---|
| `agora-api` | bearer-only | Audience of access tokens (`agora-api-audience` scope adds it). API validates `iss`, `aud`, RS256 via JWKS. |
| `agora-web` | public, PKCE S256 | Redirects `https://app.<DOMAIN>/*`. |
| `agora-mobile` | public, PKCE S256 | Redirect `org.agora.app:/oauth2redirect` (assumed scheme, change with the Flutter app id). |
| `zulip`, `mastodon` | confidential | Secrets `KC_ZULIP_CLIENT_SECRET`, `KC_MASTODON_CLIENT_SECRET`. |

Identity providers: ORCID (OIDC, endpoints from https://info.orcid.org/documentation/api-tutorials/api-tutorial-get-and-authenticate-an-orcid-id/
[UNVERIFIED: endpoint URLs written from memory]), Google, Apple. Client ids/secrets are placeholders until a human registers
the apps. Apple's secret is a signed JWT that must be regenerated at least every 6 months.

**ORCID claim.** ORCID's OIDC `sub` is the ORCID iD. The `orcid-id-claim` IdP mapper copies it to the user attribute
`orcid`; the `orcid` client scope (default on web/mobile) puts it in access tokens as claim `orcid`, which
`agora.core.auth` reads. Users who sign up with email only have no `orcid` claim until they link ORCID.
ORCID's sandbox uses `sandbox.orcid.org`; swap the URLs for testing.

**Email + password** is on with `verifyEmail=true`, password length 12, brute-force protection. SMTP comes from `.env`.

**Roles** `admin`, `moderator` are realm roles, delivered in `realm_access.roles` (what `get_principal` reads).

**Events webhook.** The API exposes `POST /v1/account/keycloak/events`. Stock Keycloak has no webhook listener. Options:
install a community event-listener SPI (jar in `/opt/keycloak/providers`, e.g. keycloak-webhook; evaluate its licence and
maintenance first, [UNVERIFIED] not checked) configured with the target URL and the secret `KC_EVENT_WEBHOOK_SECRET`,
then add its provider id to `eventsListeners` in the realm. Until then, the API creates a user on first valid token
(`get_principal`), so the webhook is an optimisation for deletes/email changes, not required for login.
