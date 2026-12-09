# Testing and CI

Every CI job is a job of `scripts/ci_local.sh`. `.github/workflows/ci.yml` (every push and pull request) and
`.github/workflows/nightly.yml` (03:17 UTC) only set up tools and call that script, so when GitHub Actions are
unavailable (billing, outage) the same jobs run on any machine with Docker, Python 3.12 and Node 22.23.5 (web/.nvmrc; package.json engines `^22.22.2 || ^24.15.0`).

```sh
scripts/ci_local.sh                      # default set (below)
scripts/ci_local.sh services-postgres    # one job
scripts/ci_local.sh lock                 # regenerate the dependency locks after editing services/pyproject.toml
scripts/ci_local.sh pg-down              # remove the throwaway Postgres container
```

| Job | What it proves | Where it runs |
| --- | --- | --- |
| `lock-check` | `services/requirements*.lock` match `services/pyproject.toml` (re-compiles with the existing pins preferred and diffs) | push, local |
| `lint` | `ruff check agora tests` | push, local |
| `services-sqlite` | the backend suite on in-memory SQLite, one pytest process per `tests/<folder>`, `CI_PARALLEL` at a time | push, local |
| `services-postgres` | the same suite on Postgres 16 + pgvector (row locks, `skip_locked`, pgvector, JSONB), one database per parallel shard | push, local |
| `concurrency` | `services/tests/pg`: real threads with separate sessions racing on the same rows (escrow approval, group join, connect accept, workspace tick); skipped without Postgres | push, local |
| `migrations` | `alembic upgrade head`, `alembic check` (models == migrations), `downgrade base`, `upgrade head` on an empty Postgres/pgvector database | push, local |
| `web` | `npm ci`, lint, vitest, `next build` | push, local |
| `flutter` | `flutter pub get`, `flutter analyze`, `flutter test` in `mobile/` (skipped locally when no Flutter is installed) | push, local |
| `e2e-mock` | `web/e2e/smoke.mock.mjs`: Chromium opens the main screens of a mock-mode build (no API, no engines); fails on 5xx, page errors, error text or an empty page | push, local |
| `compose` | `docker compose config` for all profiles, realm JSON parses, every image in `infra/docker-compose.yml` and the Dockerfile base image pinned by digest | push, local |
| `docker-build` | the API image builds from the hashed locks, with and without `EXTRAS=embeddings` | push (compose job), local on request |
| `e2e-live` | `web/e2e/mvp.live.mjs` through `scripts/live_local.sh` + `scripts/live_web.sh`: real Keycloak, chat and feed engines and the Agora API in throwaway containers (~10 GB of images, ~20 min) | nightly, local on request |

Default set: `lock-check lint services-sqlite services-postgres concurrency migrations web flutter e2e-mock compose`.

## Settings

- `CI_PY`: folder with the Python tools (default `services/.venv/bin`). The script always puts this checkout's
  `services/` first on `PYTHONPATH`, so a venv installed from another checkout still tests this one.
- `CI_PG_URL`: use an existing Postgres 16 + pgvector server (superuser, no database part, e.g.
  `postgresql+psycopg://postgres:pg@localhost:5432`). Unset (the default, also in GitHub Actions), the script starts its
  own throwaway `pgvector/pgvector:pg16` container (`agora-ci-pg-<prefix>`, port `CI_PG_PORT`=55434) with its data on
  tmpfs and fsync off. That is for test speed only: the suite resets every table before each test, and on a durable,
  shared server that took ~10 s per test (measured 2026-12-07: `tests/anomaly` 147 s on the shared server vs 22 s here).
- `CI_PG_PREFIX`: prefix of the databases the script drops and recreates (`<prefix>_s1..N`, `<prefix>_conc`,
  `<prefix>_mig`). Default `ci`. Never point it at names you care about.
- `CI_PARALLEL` (4), `CI_LOGS` (`/tmp/agora-ci`: one log and exit code per folder and backend), `FLUTTER`.

## Python dependencies (reproducible builds)

`services/pyproject.toml` lists what Agora needs; the locks pin every package and its hashes, compiled by `uv pip compile
--universal --python-version 3.12` (the Docker base image's Python):

- `requirements.lock` (runtime), `requirements-embeddings.lock`, `requirements-embeddings-bitcoin.lock` (runtime + the
  `EXTRAS` the deployments build; `services/Dockerfile` picks `requirements-<extras>.lock` and fails if it is missing),
- `requirements-dev.lock` (runtime + dev: CI and local venvs),
- `requirements-build.lock` (setuptools, the build backend for installing Agora itself with `--no-build-isolation`).

Install a dev venv: `pip install --require-hashes -r requirements-dev.lock && pip install --no-deps -e .`.
After changing dependencies in `pyproject.toml`, run `scripts/ci_local.sh lock` (needs `uv`) and commit the locks; the
`lock-check` job fails otherwise. To move a pinned version, delete its lines from the locks and run `lock` again, or run
`uv pip compile ... --upgrade-package <name>`.

## Flutter

`mobile/` follows Flutter's main channel and `mobile/pubspec.yaml` names the framework commit. CI checks out exactly that
commit; locally:

```sh
git clone --filter=blob:none --no-checkout https://github.com/flutter/flutter.git ~/flutter
git -C ~/flutter checkout <commit from mobile/pubspec.yaml>
FLUTTER=~/flutter/bin/flutter scripts/ci_local.sh flutter
```

The blobless clone keeps the tags Flutter derives its version from; a `--depth 1` clone reports version 0.0.0 and
`pub get` refuses the pubspec's SDK floor.
