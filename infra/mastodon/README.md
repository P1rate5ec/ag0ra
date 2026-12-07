# Mastodon configuration notes

Pinned to upstream `v4.7.3` (verified on the GitHub releases page 2026-12-05). We run unmodified upstream images.
Settings live in `mastodon.env` (non-secret) and `docker-compose.yml` (secrets from `infra/.env`). Each setting in
`mastodon.env` cites the doc page. The reference is https://docs.joinmastodon.org/admin/config/ ; anything marked
`[UNVERIFIED]` or lacking a citation was not re-read.

## First run
1. `docker compose --profile social up -d mastodon-db mastodon-redis`
2. Generate VAPID keys (paste into `infra/.env`):
   `docker compose run --rm mastodon-web bundle exec rails mastodon:webpush:generate_vapid_key`
3. Prepare the database: `docker compose run --rm mastodon-web bundle exec rails db:setup`
4. Start the rest: `docker compose --profile social up -d`
5. Create the admin account (OIDC-only login hides the password form, so create it with tootctl, then give it a
   Keycloak identity with the same email):
   `docker compose exec mastodon-web bin/tootctl accounts create admin --email you@example.org --confirmed --role Owner`
6. Admin UI > Server settings > Registrations: set to **Closed**. Members' accounts are created by Mastodon itself at
   their first sign-in through Keycloak (verified on 4.7.3 with registrations closed: the account is confirmed and
   approved). Agora no longer creates accounts through the API (LIVE-002).
7. Federation: with `LIMITED_FEDERATION_MODE=true`, nothing federates until an admin allows domains at
   Administration > Federation. Leave empty to be members-only.
8. Admin API token for the bridge: Administration > Development > New application, scopes
   `admin:read admin:write write:accounts`; put the token in `infra/.env` as `MASTODON_ADMIN_TOKEN`.
9. Webhook: Administration > Webhooks > Add endpoint `https://api.<DOMAIN>/v1/bridge/mastodon/events`
   (events listed in `mastodon.env`). Copy its secret into `AGORA_INTERNAL_WEBHOOK_SECRET` unless you want separate secrets.
10. Agora's OAuth app (how Agora gets each member's token, LIVE-002): register it once, with the API's callback as
    its only redirect URI and scopes `read write`:
    `curl -s -X POST https://social.<DOMAIN>/api/v1/apps -F client_name=Agora -F scopes="read write" -F redirect_uris=https://api.<DOMAIN>/v1/account/feed/callback`
    Put `client_id` / `client_secret` into `infra/.env` as `MASTODON_OAUTH_CLIENT_ID` / `MASTODON_OAUTH_CLIENT_SECRET`
    (the API refuses to start in production without them). Members then press "Connect feed" once: the API's
    `POST /v1/account/feed/link` returns the consent URL; with single sign-on it is one click.

## Keycloak client
Client `mastodon` (confidential) is in `infra/keycloak/agora-realm.json`; redirect URI
`https://social.<DOMAIN>/auth/auth/openid_connect/callback` (verified on 4.7.3 in the live-local harness, together
with the account creation at first sign-in and the OAuth consent; `services/tests/live/test_feed_sso_live.py`).

## AGPL
Mastodon is AGPL-3.0. We run it unmodified. If we ever patch it, the patch must be published to users.

## Not covered
Search (Elasticsearch/OpenSearch) is not deployed: Mastodon runs without it, full-text search is off.
