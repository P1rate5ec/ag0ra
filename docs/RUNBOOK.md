# Runbook

## Live-local test harness (phase 1)
`make live-local` starts real services in throwaway containers on this machine (Postgres with pgvector, Redis), checks the
Alembic migrations against the models, runs every backend test folder on Postgres, runs one worker pass, then deletes
everything. `make live-local-up` / `make live-local-down` keep the stack running between runs. Needs Docker and the
services venv. Nothing is exposed beyond 127.0.0.1. This is not a deployment.

**Chat engine single sign-on in the harness** (verified live 2026-12-06, docker-zulip 11.6, Keycloak 26.8.2): the
harness Zulip has `GenericOpenIdConnectBackend` on (button label "Agora") next to `EmailAuthBackend` (bootstrap
owner/admin only). Its name is `chat.localhost` (= `chat.${AGORA_DOMAIN}` with the harness `AGORA_DOMAIN=localhost`), so
the realm's `zulip` client redirect `https://chat.localhost/complete/oidc/` needs no harness-only entry; the edge on
`localhost:58100` sends `Host: chat.localhost`, and `SOCIAL_AUTH_REDIRECT_IS_HTTPS` keeps the redirect https. Keycloak is
split like the feed engine: `oidc_url` is `http://keycloak:8080/realms/agora` (discovery from inside Docker) while
`SETTING_SOCIAL_AUTH_OIDC_AUTHORIZATION_URL` / `_ID_TOKEN_ISSUER` are the browser's `http://localhost:58080/...` and
token/userinfo/JWKS the in-network URLs. `PROXY_ALLOW_RANGES=172.16.0.0/12` lets Zulip's outgoing proxy (Smokescreen)
reach Keycloak on the Docker network. Test: `tests/live/test_chat_sso_live.py` (Agora provisions the chat user, the
scripted browser signs in through "Agora" -> Keycloak -> `/complete/oidc/`, `GET /json/users/me` with only the session
cookie returns that user). Policy for a Keycloak user without a pre-created chat user: `auto_signup: False` plus the
organization's `invite_required` (on in the harness organization) -> Zulip shows "You need an invitation to join this
organization" and creates nothing, also via "Sign up with Agora". Production must keep `invite_required` on (check it in
the organization settings) or any Keycloak user could open a chat account. Recreate only the chat engine after a change:
`docker compose -p agora-live-local -f infra/live-local/compose.yml up -d --force-recreate zulip zulip-edge`, wait for
`/api/v1/server_settings`, rerun `infra/live-local/zulip/bootstrap.sh`.

**Web app against the real API** (`scripts/live_web.sh`, verified 2026-12-06: 16/16 steps). Needs the live-local stack
up (`scripts/live_local.sh up`), the services venv and `web/node_modules`. `scripts/live_web.sh` (= `up` then `e2e`):
fresh database `agora_weblive` migrated to head; chat and feed engine bootstrap outputs; a feed-engine OAuth app whose
redirect is this API's `/v1/account/feed/callback`; the `agora-web` Keycloak client also accepts `http://localhost:58500`;
test members `weblive-ada` / `weblive-bea` (password `weblive-test-only-1`); the API from this checkout as container
`agora-weblive-api` (image `agora-api:dev`, source mounted read-only) on `localhost:58510` with Keycloak tokens, the real
engines and CORS; the web app built and started on `localhost:58500` with mock mode and dev auth off and OIDC to
Keycloak. `e2e` runs `web/e2e/mvp.live.mjs` (Playwright, Chromium; skipped without its env vars): sign-in + age check,
onboarding, matching suggestion, connect request sent and accepted, the intro DM link and the group channel link opened
in the chat app through SSO, group creation, "Connect your feed" (feed engine SSO + OAuth consent), a post from Home seen
by the other member, notifications. It prints PASS/FAIL per step, exits with the number of failures, fails a step whose
Agora screen names an engine, and writes screenshots (deviceScaleFactor 2) to `./shots/agora-web-live`
(`LIVE_WEB_SHOTS`). Other commands: `reset` (fresh database under the running API; run before repeating `e2e`), `up`,
`e2e`, `down` (removes the API container and stops the web server; the stack stays). `LIVE_WEB_DEV=1 scripts/live_web.sh up`
runs `next dev` instead of a production build. Ports: `LIVE_WEB_PORT` (58500), `LIVE_WEB_API_PORT` (58510).
Harness notes: the browser-facing engine names are `https://chat.localhost` / `https://social.localhost`; the e2e maps
them to the edges with Playwright routes (a manual browser needs the same mapping) and works around LIVE-056. Keycloak
users and their chat/feed accounts persist between runs, so each run adds another intro message and group channel in the
chat app (names carry a per-run tag). The engines' own pages still say Zulip/Mastodon (LIVE-055).

Everything below is a plan from static config: the stack was validated with `docker compose config` only. Nothing has
been started, pulled or deployed, so every step is untested until someone runs it. Expect fixes on first bring-up.

## Prerequisites
A Linux host with Docker (Compose v2), 8 GB RAM minimum for the full stack, a domain with wildcard or per-subdomain DNS
(`app. api. id. chat. social. meet. media.` -> host), ports 80, 443, and UDP 10000 open, and SMTP credentials.
See `docs/NEEDS_HUMAN.md`.

## Bring-up order
```
cd infra
./scripts/gen-secrets.sh          # writes .env and env/*.env (chmod 600) with random secrets (per-service secrets: docs/security/CREDENTIALS.md); then edit DOMAIN, SMTP_*, ACME_EMAIL
make -C .. compose-config         # static check
docker compose --profile core --profile proxy up -d      # 1. Agora DB/Redis/API/web + Caddy
docker compose --profile id up -d                         # 2. Keycloak (imports realm agora)
docker compose --profile media up -d                      # 3. MinIO
docker compose --profile video up -d                      # 4. Jitsi
docker compose --profile chat up -d                       # 5. Zulip
docker compose --profile social up -d                     # 6. Mastodon
```
Profiles can run alone: e.g. `--profile core` for the API with no identity provider (use `AGORA_DEV_AUTH=true` only in dev).
The `web` service needs `../web/Dockerfile` (owned by the web app).

## First-run steps
1. **Keycloak** (`https://id.DOMAIN`): log in with `KC_ADMIN_*`, check realm `agora`, set real ORCID/Google/Apple client
   ids in `.env` and recreate the container (IdP values are only imported on the first import; otherwise edit them in the console). Test email verification.
2. **MinIO**: console on `minio:9001` (not published; use `docker compose exec` or an SSH tunnel). Create buckets
   `mastodon-media`, `zulip-uploads`, `zulip-avatars`, an app access key (`MINIO_APP_ACCESS_KEY/SECRET_KEY`), and an anonymous-download policy only on the paths that must be public.
3. **Zulip**: create the realm: `docker compose exec -u zulip zulip /home/zulip/deployments/current/manage.py generate_realm_creation_link`, then follow `infra/zulip/README.md` (OIDC snippet, DM policy, bridge bot, outgoing webhook, Jitsi).
4. **Mastodon**: follow `infra/mastodon/README.md` (VAPID, `db:setup`, admin account, registrations closed, webhook, admin token).
5. Put the bridge credentials into `.env` (`ZULIP_BOT_*`, `MASTODON_ADMIN_TOKEN`) and `docker compose up -d api`.
6. Smoke test: sign up through `app.DOMAIN`, confirm the account module created Zulip and Mastodon users.

## Backups
Target (untested): `infra/backup/` and docs/security/BACKUP_AND_RESTORE.md. The manual commands below remain the fallback.
- Postgres (three servers): `docker compose exec agora-db pg_dump -U $AGORA_DB_USER -Fc $AGORA_DB_NAME > agora.dump`; likewise
  `zulip-db` (db `zulip`), `mastodon-db` (db `mastodon`) and Keycloak (`$KC_DB_NAME` on `agora-db`). Nightly, off-host, encrypted, restore-tested.
- Volumes: `zulip-data` (settings, secrets, uploads if local), `minio-data`, `caddy-data` (certificates).
- Keep `.env` in a password manager: without `SECRET_KEY_BASE`, OTP and encryption keys, a Mastodon restore is unreadable.
- Zulip has its own export/backup tooling: https://zulip.readthedocs.io/en/latest/production/export-and-import.html

## Upgrades
Zulip and Mastodon are pinned to exact upstream releases. We run upstream images; if we fork, keep patches minimal and
rebase onto each release tag.
1. Read the release notes (Zulip: docker-zulip releases + zulip release notes; Mastodon: GitHub release, especially "Upgrade notes").
2. Back up (above). 3. Bump the tag in `docker-compose.yml`, `docker compose pull <svc>`.
4. Mastodon: run pre-deploy migrations `SKIP_POST_DEPLOYMENT_MIGRATIONS=true rails db:migrate`, restart, then `rails db:migrate`; never skip more than one minor version. Zulip: the image migrates on start; one version step at a time.
5. Keycloak: back up the DB first; upgrade one minor at a time. 6. Re-verify the image tags marked `[UNVERIFIED]` in the compose file.

## Not production-ready
- Nothing has been run. Compose files, env names for Zulip's `SETTING_*`/`SECRETS_*`, Jitsi env and MinIO tag need a first-boot pass.
- Image digests for Docker Hub and ghcr images are pinned in `docker-compose.yml`; Keycloak and MinIO (quay.io) are still tag-only (docs/security/SUPPLY_CHAIN.md). Tags marked `[UNVERIFIED]` were not checked for currency; MinIO's community distribution status needs a decision.
- No HA, no CDN, no OpenSearch for Mastodon. Monitoring, log shipping and backups now have designs and config, **none of it run or tested**: alert rules and redacting Vector configs in `infra/monitoring/` (docs/security/MONITORING.md; no `/metrics` endpoint exists in the app yet), encrypted append-only backups, systemd timers and a restore-drill script in `infra/backup/` (docs/security/BACKUP_AND_RESTORE.md). Until a human provisions the telemetry and backup hosts and runs the first restore drill, treat backups as not working.
- Keycloak webhook extension for `/v1/account/keycloak/events` is not selected or installed.
- Zulip mobile push for the branded app needs our own Apple/Google keys; until then it will not work.
- Secrets are env variables on one host; move to a secret manager for production.
- Jitsi: JWT auth is on and guests are off. Agora's call links (`requests` intro calls, `bots`, paper rooms, Over My Shoulder) go through `/meet/<kind>/<ref>`, which hands each member a fresh signed link; verified live 2026-12-06 with `infra/deploy/test-server/e2e.sh video` (two members, media through the videobridge on UDP 10000; unsigned, expired, wrong-room and forged tokens refused). Zulip's own call button still makes bare room URLs, which this Jitsi refuses. No TURN server is deployed: members on networks that block UDP 10000 cannot get media.
- Legal: privacy jurisdiction/region, terms, 18+ gating, and data-protection review are human tasks.

## Test server: secure analysis sandbox (Neutral Ground, Traveling Analysis, Score, Referee, Look Then Pay)
Overlay `infra/deploy/test-server/compose.sandbox.yml`: `exec-docker` (its own Docker daemon, Docker-in-Docker, on the
internal network `sandbox` only, no bridge network, no route out), `ng-executor` (the only Docker client: TLS client
cert, Ed25519 public key only, no database credentials) and `exec-worker` (runs only the `@exec` jobs; the general
worker gets `AGORA_WORKER_EXCLUDE=@exec`). api/worker/exec-worker send signed envelopes to `ng-executor` over the
internal network `exec`. The host Docker socket is mounted nowhere.
- Settings and keys: `sudo deploy/test-server/sandbox-setup.sh env` (setup.sh calls it), then recreate
  `api worker exec-worker ng-executor`. Job image (digest-pinned, loaded from the host because exec-docker cannot
  pull): `sudo deploy/test-server/sandbox-setup.sh image` after `./dc --profile all up -d exec-docker`.
- Live proof: `/opt/agora/infra/deploy/test-server/sandbox-check.sh` (wiring checks, then two fresh members open a
  Neutral Ground, run a job in a sandbox container that reports it had only `lo`, sign, read, wipe).
- Changing the job image: update IMAGE/DIGEST in sandbox-setup.sh, rerun `env` and `image`, recreate the four services.
