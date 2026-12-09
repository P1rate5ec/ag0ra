#!/usr/bin/env bash
# Every CI job, runnable on a developer machine (GitHub Actions on this repo can be blocked by billing; the workflow in
# .github/workflows/ci.yml calls this same script, so a job means the same thing in both places). docs/TESTING.md.
#
#   scripts/ci_local.sh                 the default set: lock-check lint services-sqlite services-postgres concurrency
#                                       migrations web flutter e2e-mock compose
#   scripts/ci_local.sh <job> [job...]  only those jobs
#   scripts/ci_local.sh lock            regenerate services/requirements*.lock after a pyproject change (needs uv)
#
# Jobs: lock-check lint services-sqlite services-postgres concurrency migrations web flutter e2e-mock e2e-live compose
#       docker-build pg-down. e2e-live (live-local harness: Keycloak, Zulip, Mastodon in containers, ~10 GB of images, ~20 min)
#       and docker-build are not in the default set.
# Settings (environment):
#   CI_PY             directory with python/pytest/ruff/alembic (default services/.venv/bin)
#   CI_PG_URL         an existing Postgres 16 + pgvector server (superuser), no database part. Unset (default): the script
#                     starts its own throwaway container agora-ci-pg-<prefix> on CI_PG_PORT (55434), tmpfs, fsync off.
#   CI_PG_PREFIX      prefix of the databases this script creates and drops (default ci): <prefix>_s1.., <prefix>_mig,
#                     <prefix>_conc. They are dropped and recreated on every run.
#   CI_FOLDER_TIMEOUT seconds per test folder before it counts as failed (default 3600; exit code 124 in the log)
#   CI_PARALLEL       pytest processes for the per-folder jobs (default 4; each Postgres shard gets its own database)
#   CI_LOGS           folder for per-folder logs (default /tmp/agora-ci)
#   FLUTTER           flutter binary (default: flutter on PATH, else /home/user/flutter/bin/flutter); job skipped if none
set -uo pipefail
ROOT="${CI_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
SVC="$ROOT/services"
PY="${CI_PY:-$SVC/.venv/bin}"
PG_URL="${CI_PG_URL:-}"
PREFIX="${CI_PG_PREFIX:-ci}"
PAR="${CI_PARALLEL:-4}"
LOGS="${CI_LOGS:-/tmp/agora-ci}"
PG_IMAGE="pgvector/pgvector:pg16@sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f"
PW_VERSION="1.57.0"
# Always test THIS checkout's code, whichever venv runs it.
export PYTHONPATH="$SVC${PYTHONPATH:+:$PYTHONPATH}"
mkdir -p "$LOGS"
declare -A RESULT=()

log() { printf '\n== %s\n' "$*"; }

# ------------------------------------------------------------------ dependency locks (audit H9)
# One hashed lock per install the project makes: runtime (Docker default), runtime + each EXTRAS combination the
# deployments build (services/Dockerfile picks requirements-<extras>.lock), dev (CI), and the build backend.
LOCKS=(":requirements.lock" "dev:requirements-dev.lock" "embeddings:requirements-embeddings.lock"
       "embeddings,bitcoin:requirements-embeddings-bitcoin.lock")

compile_locks() {  # $1 = output folder; existing pins in it are kept (uv prefers them), new requirements resolved
  local out="$1" spec extras file args x
  command -v uv >/dev/null || { echo "uv not found (pip install uv)"; return 1; }
  for spec in "${LOCKS[@]}"; do
    extras="${spec%%:*}"; file="${spec#*:}"; args=()
    IFS=, read -ra xs <<<"$extras"; for x in "${xs[@]}"; do args+=(--extra "$x"); done
    (cd "$SVC" && uv pip compile -q pyproject.toml "${args[@]}" --universal --python-version 3.12 --generate-hashes \
      --custom-compile-command "scripts/ci_local.sh lock" -o "$out/$file") || return 1
  done
  (cd "$SVC" && echo "setuptools" | uv pip compile -q - --universal --python-version 3.12 --generate-hashes \
    --custom-compile-command "scripts/ci_local.sh lock" -o "$out/requirements-build.lock") || return 1
}

job_lock() { compile_locks "$SVC"; }

job_lock_check() {  # fails when pyproject.toml dependencies changed without regenerating the locks
  local tmp rc=0 f; tmp="$(mktemp -d)"
  cp "$SVC"/requirements*.lock "$tmp"/
  compile_locks "$tmp" || return 1
  for f in "$SVC"/requirements*.lock; do
    diff -u "$f" "$tmp/$(basename "$f")" >/dev/null || { echo "out of date: services/$(basename "$f")"; \
      diff -u "$f" "$tmp/$(basename "$f")" | head -40; rc=1; }
  done
  rm -rf "$tmp"
  [ $rc = 0 ] && echo "locks match services/pyproject.toml" || echo "run: scripts/ci_local.sh lock"
  return $rc
}

job_lint() { (cd "$SVC" && "$PY/ruff" check agora tests); }

# ------------------------------------------------------------------ Postgres helpers
pg_dsn() { echo "${PG_URL/postgresql+psycopg:/postgresql:}/$1"; }

pg_ready() { "$PY/python" -c "import psycopg,sys; psycopg.connect(sys.argv[1], connect_timeout=3).close()" \
  "$(pg_dsn postgres)" >/dev/null 2>&1; }

# Without CI_PG_URL the script runs its own throwaway Postgres 16 + pgvector: data on tmpfs, fsync off. Test speed
# only (never for real data): the suite resets ~340 tables before every test, and on a durable, shared server that
# TRUNCATE alone took ~10 s per test here (15x slower than this container).
PG_CONTAINER="agora-ci-pg-${PREFIX}"
ensure_pg() {
  if [ -n "${CI_PG_URL:-}" ]; then
    pg_ready || { echo "no Postgres at $PG_URL"; return 1; }; return 0
  fi
  PG_URL="postgresql+psycopg://postgres:pg@localhost:${CI_PG_PORT:-55434}"
  pg_ready && return 0
  echo "starting throwaway Postgres $PG_CONTAINER on :${CI_PG_PORT:-55434} (scripts/ci_local.sh pg-down removes it)"
  docker rm -f "$PG_CONTAINER" >/dev/null 2>&1 || true
  docker run -d --name "$PG_CONTAINER" --tmpfs /var/lib/postgresql/data:rw,size=4g -e POSTGRES_PASSWORD=pg \
    -p "${CI_PG_PORT:-55434}:5432" "$PG_IMAGE" -c fsync=off -c synchronous_commit=off -c full_page_writes=off \
    -c max_connections=200 >/dev/null || return 1
  for _ in $(seq 1 60); do pg_ready && sleep 2 && pg_ready && return 0; sleep 1; done
  echo "Postgres did not come up"; return 1
}

job_pg_down() { docker rm -f "$PG_CONTAINER" >/dev/null 2>&1; echo "removed $PG_CONTAINER"; }

fresh_db() {  # drop + create database $1 with pgvector
  "$PY/python" - "$(pg_dsn postgres)" "$(pg_dsn "$1")" "$1" <<'EOF' || return 1
import sys, psycopg
admin, target, name = sys.argv[1:]
with psycopg.connect(admin, autocommit=True) as c:
    c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    c.execute(f'CREATE DATABASE "{name}"')
with psycopg.connect(target, autocommit=True) as c:
    c.execute("CREATE EXTENSION IF NOT EXISTS vector")
EOF
}

# ------------------------------------------------------------------ services suite, one pytest process per folder
test_folders() {  # every tests/<dir>/ except pg (its own job; it skips without Postgres anyway)
  local d; for d in "$SVC"/tests/*/; do
    d="$(basename "$d")"; case "$d" in __pycache__|pg) continue;; esac; echo "$d"; done
}

run_shard() {  # $1 shard number, $2 backend (sqlite|postgres), rest: folders. Writes <logs>/<backend>/<folder>.{log,rc}
  local shard="$1" backend="$2"; shift 2
  local url="" d
  [ "$backend" = postgres ] && url="${PG_URL}/${PREFIX}_s${shard}"
  for d in "$@"; do
    # timeout: a test that leaves a transaction open blocks the next TRUNCATE on Postgres forever.
    (cd "$SVC" && AGORA_TEST_DATABASE_URL="$url" timeout "${CI_FOLDER_TIMEOUT:-3600}" "$PY/pytest" -o addopts= -p no:cacheprovider -q \
      -p no:warnings "tests/$d" >"$LOGS/$backend/$d.log" 2>&1)
    echo $? >"$LOGS/$backend/$d.rc"
  done
}

run_suite() {  # $1 backend
  local backend="$1" i n=0 rc=0 d line
  local -a folders shards
  mapfile -t folders < <(test_folders)
  rm -rf "${LOGS:?}/$backend"; mkdir -p "$LOGS/$backend"
  for ((i = 1; i <= PAR; i++)); do shards[i]=""; done
  for d in "${folders[@]}"; do shards[$((n % PAR + 1))]+="$d "; n=$((n + 1)); done
  if [ "$backend" = postgres ]; then
    ensure_pg || return 1
    for ((i = 1; i <= PAR; i++)); do fresh_db "${PREFIX}_s$i" || return 1; done
  fi
  for ((i = 1; i <= PAR; i++)); do
    # shellcheck disable=SC2086
    run_shard "$i" "$backend" ${shards[i]} &
  done
  wait
  for d in "${folders[@]}"; do
    line="$(grep -E '[0-9]+ (passed|failed|error)' "$LOGS/$backend/$d.log" | tail -n 1)"
    if [ "$(cat "$LOGS/$backend/$d.rc" 2>/dev/null)" = 0 ]; then
      printf '  ok    %-22s %s\n' "$d" "$line"
    else
      [ "$(cat "$LOGS/$backend/$d.rc" 2>/dev/null)" = 124 ] && line="TIMEOUT (CI_FOLDER_TIMEOUT)"
      printf '  FAIL  %-22s %s (log %s)\n' "$d" "${line:-no summary}" "$LOGS/$backend/$d.log"; rc=1
    fi
  done
  return $rc
}

job_services_sqlite() { run_suite sqlite; }
job_services_postgres() { run_suite postgres; }

job_concurrency() {  # tests/pg: real threads, separate sessions, row locks (skips itself without Postgres)
  ensure_pg || return 1
  [ -n "$(ls "$SVC"/tests/pg/test_*.py 2>/dev/null)" ] || { echo "no tests in services/tests/pg yet"; return 0; }
  fresh_db "${PREFIX}_conc" || return 1
  (cd "$SVC" && AGORA_TEST_DATABASE_URL="${PG_URL}/${PREFIX}_conc" timeout 900 "$PY/pytest" -o addopts= \
    -p no:cacheprovider -q -p no:warnings -rs tests/pg)
}

job_migrations() {  # alembic upgrade head + alembic check on an EMPTY Postgres/pgvector database
  ensure_pg || return 1
  fresh_db "${PREFIX}_mig" || return 1
  (cd "$SVC" && AGORA_DATABASE_URL="${PG_URL}/${PREFIX}_mig" "$PY/alembic" upgrade head >"$LOGS/migrations.log" 2>&1 \
    && AGORA_DATABASE_URL="${PG_URL}/${PREFIX}_mig" "$PY/alembic" check 2>&1 | tee -a "$LOGS/migrations.log" | tail -n 3 \
    && grep -q "No new upgrade operations detected" "$LOGS/migrations.log") || { tail -n 30 "$LOGS/migrations.log"; return 1; }
  # Down to base and up again, on Postgres (tests/core/test_migrations.py does the same on SQLite).
  (cd "$SVC" && AGORA_DATABASE_URL="${PG_URL}/${PREFIX}_mig" "$PY/alembic" downgrade base >>"$LOGS/migrations.log" 2>&1 \
    && AGORA_DATABASE_URL="${PG_URL}/${PREFIX}_mig" "$PY/alembic" upgrade head >>"$LOGS/migrations.log" 2>&1) \
    || { echo "downgrade base / upgrade head failed on Postgres"; tail -n 30 "$LOGS/migrations.log"; return 1; }
  # Down to a mid-history merge (7e2c9a4b1d60) and back, then alembic check again: later migrations' downgrades and
  # data steps run on a database that already holds every table.
  (cd "$SVC" && AGORA_DATABASE_URL="${PG_URL}/${PREFIX}_mig" "$PY/alembic" downgrade 7e2c9a4b1d60 >>"$LOGS/migrations.log" 2>&1 \
    && AGORA_DATABASE_URL="${PG_URL}/${PREFIX}_mig" "$PY/alembic" upgrade head >>"$LOGS/migrations.log" 2>&1 \
    && AGORA_DATABASE_URL="${PG_URL}/${PREFIX}_mig" "$PY/alembic" check >>"$LOGS/migrations.log" 2>&1) \
    || { echo "downgrade 7e2c9a4b1d60 / upgrade head / check failed on Postgres"; tail -n 30 "$LOGS/migrations.log"; return 1; }
  echo "upgrade head, check, downgrade base, upgrade head, downgrade 7e2c9a4b1d60, upgrade head, check: ok"
}

# ------------------------------------------------------------------ web, mobile, browser
# Node must match web/.nvmrc / package.json engines (audit Kimi H9); check-node fails fast with a clear message.
job_web() { (cd "$ROOT/web" && node scripts/check-node.mjs && npm ci --no-audit --no-fund && npm run lint && npm run typecheck \
  && npm test --if-present && npm run build); }

find_flutter() {
  if [ -n "${FLUTTER:-}" ]; then echo "$FLUTTER"; return; fi
  command -v flutter 2>/dev/null && return
  [ -x /home/user/flutter/bin/flutter ] && echo /home/user/flutter/bin/flutter
}

job_flutter() {  # mobile/ needs Flutter from the main channel (mobile/pubspec.yaml names the commit)
  local fl; fl="$(find_flutter)"
  [ -n "$fl" ] || { echo "SKIP: flutter not installed (set FLUTTER=...)"; RESULT[flutter]=skipped; return 0; }
  (cd "$ROOT/mobile" && "$fl" --version | head -n 1 && "$fl" pub get && "$fl" analyze && "$fl" test)
}

playwright_path() {  # Playwright $PW_VERSION + Chromium in a cache folder outside the repo; prints its node_modules
  local dir="${CI_PW_DIR:-$HOME/.cache/agora-ci-playwright}"
  if [ ! -d "$dir/node_modules/playwright" ]; then
    mkdir -p "$dir" && (cd "$dir" && npm init -y >/dev/null && npm i --no-audit --no-fund -s "playwright@$PW_VERSION" \
      >/dev/null) || return 1
  fi
  if ! (cd "$dir" && { npx playwright install --with-deps chromium >/dev/null 2>&1 \
        || npx playwright install chromium >/dev/null 2>&1; }); then
    # Playwright's browser CDN can be unreachable (sandboxed networks): fall back to an installed Chrome/Chromium.
    local exe; exe="$(command -v google-chrome chromium chromium-browser 2>/dev/null | head -n 1)"
    [ -n "$exe" ] || { echo "no Chromium: Playwright download failed and none installed" >&2; return 1; }
    echo "Playwright's Chromium download failed; using $exe" >&2
    echo "$exe" >"$LOGS/chromium-path"
  fi
  echo "$dir/node_modules"
}

job_e2e_mock() {  # build the web app in mock mode, serve it, walk the main screens and the core journey in Chromium
  local port="${CI_E2E_PORT:-3917}" nm pid rc
  rm -f "$LOGS/chromium-path"
  nm="$(playwright_path)" || { echo "could not install Playwright/Chromium"; return 1; }
  [ -f "$LOGS/chromium-path" ] && export AGORA_SMOKE_CHROMIUM="$(cat "$LOGS/chromium-path")"
  (cd "$ROOT/web" && node scripts/check-node.mjs && { [ -d node_modules ] || npm ci --no-audit --no-fund; } \
    && NEXT_PUBLIC_API_MOCK=1 npx next build >"$LOGS/e2e-build.log" 2>&1) \
    || { tail -n 30 "$LOGS/e2e-build.log"; return 1; }
  (cd "$ROOT/web" && NEXT_PUBLIC_API_MOCK=1 exec npx next start -p "$port" >"$LOGS/e2e-web.log" 2>&1) & pid=$!
  for _ in $(seq 1 60); do curl -sf -o /dev/null "http://localhost:$port/signin" && break; sleep 1; done
  NODE_PATH="$nm" AGORA_SMOKE_WEB_URL="http://localhost:$port" AGORA_SMOKE_SHOTS="$LOGS/e2e-shots" \
    node "$ROOT/web/e2e/smoke.mock.mjs"; rc=$?
  # Core journey (sign-up -> onboarding -> discover -> request -> connection -> group/feed/chat), phone and desktop.
  NODE_PATH="$nm" AGORA_SMOKE_WEB_URL="http://localhost:$port" AGORA_SMOKE_SHOTS="$LOGS/e2e-shots" \
    node "$ROOT/web/e2e/journey.mock.mjs" || rc=$((rc + 1))
  kill "$pid" 2>/dev/null; pkill -f "next start -p $port" 2>/dev/null; fuser -k "$port/tcp" >/dev/null 2>&1
  return $rc
}

job_e2e_live() {  # one live walk (web/e2e/mvp.live.mjs) against real Keycloak, chat and feed engines in containers
  local nm rc; nm="$(playwright_path)" || return 1
  export NODE_PATH="$nm"
  docker image inspect agora-api:dev >/dev/null 2>&1 || docker build -t agora-api:dev "$SVC" || return 1
  "$ROOT/scripts/live_local.sh" up || { "$ROOT/scripts/live_local.sh" down; return 1; }
  "$ROOT/scripts/live_web.sh" all; rc=$?
  "$ROOT/scripts/live_web.sh" down; "$ROOT/scripts/live_local.sh" down
  return $rc
}

# ------------------------------------------------------------------ infra
job_compose() {
  (cd "$ROOT/infra" && docker compose --env-file .env.example --profile all config -q) || return 1
  python3 -c "import json;json.load(open('$ROOT/infra/keycloak/agora-realm.json'))" || return 1
  # Every image is pinned by digest, except the ones listed here with the reason in the compose file.
  local unpinned; unpinned="$(grep -nE '^\s+image:' "$ROOT/infra/docker-compose.yml" | grep -v '@sha256:' \
    | grep -v 'quay.io/minio/minio:')"
  [ -z "$unpinned" ] || { echo "images without a digest in infra/docker-compose.yml:"; echo "$unpinned"; return 1; }
  grep -qE '^FROM \$\{PYTHON_IMAGE\}' "$SVC/Dockerfile" && grep -qE '^ARG PYTHON_IMAGE=.*@sha256:' "$SVC/Dockerfile" \
    || { echo "services/Dockerfile base image is not pinned by digest"; return 1; }
  echo "compose config ok, images pinned"
}

job_docker_build() { docker build -t agora-api:ci "$SVC" && docker build --build-arg EXTRAS=embeddings -t agora-api:ci-emb "$SVC"; }

# ------------------------------------------------------------------ main
DEFAULT=(lock-check lint services-sqlite services-postgres concurrency migrations web flutter e2e-mock compose)
JOBS=("$@"); [ ${#JOBS[@]} -gt 0 ] || JOBS=("${DEFAULT[@]}")
overall=0
for j in "${JOBS[@]}"; do
  fn="job_${j//-/_}"
  declare -F "$fn" >/dev/null || { echo "unknown job: $j"; exit 2; }
  log "$j"
  start=$SECONDS
  if "$fn"; then RESULT[$j]="${RESULT[$j]:-ok}"; else RESULT[$j]=FAIL; overall=1; fi
  RESULT[$j]="${RESULT[$j]} ($((SECONDS - start))s)"
done
log "summary"
for j in "${JOBS[@]}"; do printf '  %-18s %s\n' "$j" "${RESULT[$j]}"; done
exit $overall
