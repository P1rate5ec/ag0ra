# Architecture (as built)

One app and one login on top of three backends: Zulip (chat), Mastodon (feed) and the Agora API (everything else).
Zulip and Mastodon are unmodified upstream servers. Only `agora.core.bridge` implementations write into them.
Definition of the stack: `infra/docker-compose.yml`. Nothing is deployed from this repo.

## System

```mermaid
flowchart LR
  subgraph Clients
    Web[Web app<br/>app.DOMAIN]
    Mob[Flutter app]
  end
  Caddy[Caddy reverse proxy<br/>TLS, subdomains]
  subgraph Agora
    API[Agora API<br/>FastAPI modular monolith<br/>api.DOMAIN]
    PG[(Postgres + pgvector)]
    R[(Redis<br/>event stream)]
  end
  KC[Keycloak<br/>id.DOMAIN]
  subgraph Chat
    Z[Zulip<br/>chat.DOMAIN]
    ZDB[(Zulip Postgres, RabbitMQ,<br/>Redis, memcached)]
  end
  subgraph Social
    M[Mastodon web + streaming + sidekiq<br/>social.DOMAIN]
    MDB[(Mastodon Postgres, Redis)]
  end
  J[Jitsi<br/>meet.DOMAIN]
  S3[(MinIO<br/>media.DOMAIN)]
  IdP[ORCID / Google / Apple]
  LLM[Claude API]

  Web --> Caddy
  Mob --> Caddy
  Caddy --> API & KC & Z & M & J & S3 & Web
  KC --- IdP
  Z -- OIDC --> KC
  M -- OIDC --> KC
  API -- JWT via JWKS --> KC
  KC -- events webhook --> API
  API --> PG
  API --> R
  API -- bridge: REST --> Z
  API -- bridge: admin API --> M
  Z -- outgoing webhook --> API
  M -- webhooks --> API
  Z --> ZDB
  M --> MDB
  Z --> S3
  M --> S3
  API -. optional .-> LLM
  Z -- call button --> J
```

Network layout in compose: `edge` (proxy-reachable), `backend` (API, Keycloak, Postgres), and internal-only networks
`zulip-internal`, `mastodon-internal` for their databases and caches, so those cannot be reached from the API or the
internet. Zulip, Mastodon and Agora have separate Postgres databases (Keycloak has its own database on the Agora server).

## Modules (`services/agora/modules/`)

Auto-discovered packages, each with `models.py`, `service.py`, `router.py` under `/v1`, optional `handlers.py`, `api.py`.
Present at the time of writing: account, agents, bots, bridge, escrow, feed, governance, groups, integrations, ipregistry,
ledger, matching, missingpiece, moderation, notifications, paperrooms, payments, profile, requests, seal, vault, workspaces.
Not every module is complete; see each module's README and `docs/ASSUMPTIONS.md`. Core (`services/agora/core/`): auth,
bridge interfaces, config, db, embeddings, events, groups, llm, models, notify.

## Data flow: signup -> match -> request -> interview -> group

1. **Signup.** User signs up in Keycloak (ORCID, Google, Apple or email+password with verified email). Web/mobile
   get an access token (PKCE) with audience `agora-api` and an `orcid` claim if ORCID was used.
2. **First API call.** `get_principal` validates the JWT (issuer, audience, JWKS) and creates the `User` row, then publishes
   `user.created`. The account module provisions the Zulip and Mastodon accounts through the bridges and stores the id map.
   Keycloak may also call `POST /v1/account/keycloak/events` (needs an extension, see `infra/keycloak/README.md`).
3. **Profile and import.** Onboarding fills the profile module (`profile.updated`); integrations imports works from
   ORCID/OpenAlex (`integrations.synced`); matching refreshes the fingerprint (`matching.fingerprint_updated`).
4. **Match.** Matching searches pgvector neighbours with hard filters and block checks (`moderation.api.is_blocked`).
5. **Request.** A human sends a connect request (`require_human`; agents cannot) -> `request.created`. Accept ->
   `request.accepted`.
6. **Interview.** On accept the bridge bot opens a Zulip DM (the only way a DM starts, because user-to-user DMs are
   restricted in Zulip), posts starter questions and a link on our Jitsi. After the call each side privately rates fit
   (`interview.rated`), which feeds matching.
7. **Group.** Accepted pairs can form a group (`group.*` events); the groups module syncs a Zulip channel. Groups may
   have labelled AI agents; agents never act for a person without approval.

## Event stream

`agora.core.events.publish(db, "<module>.<fact>", payload)` runs in-process handlers in the publisher's transaction,
writes the `event_log` table, and appends to the Redis stream `agora:events` when `AGORA_REDIS_URL` is set, so workers
can consume it. External producers: Zulip outgoing webhook -> `POST /v1/bridge/zulip/events`; Mastodon webhooks ->
`POST /v1/bridge/mastodon/events`; Keycloak -> `POST /v1/account/keycloak/events`. Webhook routes authenticate with
shared secrets from `.env`. [Route paths are the agreed ones; check the bridge and account READMEs for the final names.]

## Trust boundaries

| Boundary | Rule |
|---|---|
| Internet -> Caddy | Only 80/443 and Jitsi UDP 10000 are published. All backends are on private docker networks. |
| Client -> API | Bearer JWT from Keycloak; membership/ownership checked per route. `AGORA_DEV_AUTH` must be false in prod. |
| API -> Zulip/Mastodon | Bridge bot key and Mastodon admin token, held only by the API. Users get tokens for each backend only via OIDC. |
| Zulip/Mastodon/Keycloak -> API | Webhooks verified by shared secret; payloads are untrusted text. |
| User, agent and web text -> LLM | Never placed in a system prompt; AI agents are labelled; sending in a person's name needs human approval. |
| Databases | Separate DBs for Agora, Zulip, Mastodon; Zulip and Mastodon DBs are on internal-only networks. |
| Media | MinIO behind `media.` with per-app access keys; buckets are private unless a path is intentionally public. |
| Federation | Mastodon limited federation + authorized fetch: members-only until an admin allows domains. |

## Not covered here
Search (OpenSearch), monitoring (Prometheus/Grafana/Sentry), CDN, Kubernetes, LiveKit, backups automation: see `docs/RUNBOOK.md`.
