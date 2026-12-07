# Agora

Agora (working name in older documents: Group Study) is a private knowledge-sharing app for researchers and teams using AI. People sign up with a research profile, get matched with others (including across fields), send connect requests, hold short intro interviews, and work together in groups that include labelled AI agents. It also has a social feed and a set of trust features between groups, such as sealed timestamps, an encrypted idea vault, escrow for paying collaborators, and an IP records system.

Chat is a stock Zulip server and the feed is a stock Mastodon server; Agora's own backend sits beside them.

## Where things stand

This is an early prototype. Most features are built and tested only against stand-ins. Nothing here has been audited, and it is not ready for production use.

This public repository is a snapshot of the code. Internal planning, security review and business documents are kept private, so some links in module READMEs point to documents that are not included here.

## What is in this repository

- `services/`: Python (FastAPI) backend, one package per feature under `services/agora/modules/`.
- `web/`: Next.js web app (runs in mock mode without a backend).
- `mobile/`: Flutter app forked from the Zulip phone app (see `mobile/UPSTREAM.md`).
- `infra/`: Docker Compose definitions for Zulip, Mastodon, Keycloak, Jitsi, Postgres, Redis and the web proxy.
- `docs/`: architecture and runbook.

## Documents

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how the pieces fit together.
- [docs/RUNBOOK.md](docs/RUNBOOK.md): bring-up plan for the server stack (untested).

## Licence

No licence has been chosen yet, so all rights are reserved for now.

## Reporting a security issue

Please do not open a public issue. Use GitHub's private vulnerability reporting on this repository instead.

## Quick start

```
make test            # backend tests (no network)
make dev             # API on :8000 with dev sign-in and fakes
cd web && npm install && cp .env.example .env.local && npm run dev   # web on :3000, mock mode
make compose-config  # validate the server definitions without starting them
```
