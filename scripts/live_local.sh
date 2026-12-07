#!/usr/bin/env bash
# Live-local harness: real services in throwaway containers on this machine, never a public server.
#   scripts/live_local.sh up      start the stack and wait until healthy
#   scripts/live_local.sh test    migrations check + full backend suite on Postgres/pgvector (incl. tests/live
#                                 against Keycloak, Mastodon and Zulip) + one worker pass
#   scripts/live_local.sh brand   apply the engines' Agora admin settings (also run by `test` after bootstrap)
#   scripts/live_local.sh down    stop and delete everything (containers and data)
#   scripts/live_local.sh all     up, test, down (down runs even if tests fail)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE=(docker compose -f "$ROOT/infra/live-local/compose.yml")
PG_PORT="${LIVE_LOCAL_PG_PORT:-55433}"
PG_BASE="postgresql+psycopg://agora:agora-test-only@127.0.0.1:${PG_PORT}"
PY="$ROOT/services/.venv/bin"

psql_admin() { "${COMPOSE[@]}" exec -T db psql -v ON_ERROR_STOP=1 -U agora -d agora -c "$1" >/dev/null; }

fresh_db() {  # drop and recreate a database inside the throwaway container
  psql_admin "DROP DATABASE IF EXISTS $1"
  psql_admin "CREATE DATABASE $1"
}

up() {
  "$ROOT/infra/branding/scripts/build-edge.sh" >/dev/null  # the chat edge mounts its output (git-ignored)
  "${COMPOSE[@]}" up -d --wait
}

brand() {  # engine admin settings for "members only ever see Agora" (idempotent; infra/engine-brand/README.md)
  "$ROOT/infra/engine-brand/apply.sh" || echo "WARN: infra/engine-brand/apply.sh reported a problem" >&2
}

down() { "${COMPOSE[@]}" down -v --remove-orphans; }

wait_zulip() {  # docker-zulip has no healthcheck and takes minutes to boot (puppet, migrations, supervisord)
  local url="http://localhost:${LIVE_LOCAL_ZULIP_PORT:-58100}/api/v1/server_settings"
  for _ in $(seq 1 120); do
    curl -sf -m 5 "$url" | grep -q '"zulip_version"' && return 0
    sleep 5
  done
  echo "WARN: Zulip did not answer at $url within 10 minutes" >&2
}

run_tests() {
  cd "$ROOT/services"
  local failed=()
  export AGORA_LIVE_KEYCLOAK_URL="http://localhost:${LIVE_LOCAL_KC_PORT:-58080}"
  export AGORA_LIVE_MASTODON_URL="http://localhost:${LIVE_LOCAL_MASTODON_PORT:-58090}"
  local boot
  boot="$("${COMPOSE[@]}" exec -T mastodon-web bin/rails runner /harness/bootstrap.rb 2>/dev/null)"
  AGORA_LIVE_MASTODON_ADMIN_TOKEN="$(sed -n 's/^ADMIN_TOKEN=//p' <<<"$boot")"
  AGORA_LIVE_MASTODON_APP_TOKEN="$(sed -n 's/^APP_TOKEN=//p' <<<"$boot")"
  AGORA_LIVE_MASTODON_PEOPLE="$(sed -n 's/^PEOPLE=//p' <<<"$boot")"
  AGORA_LIVE_MASTODON_OAUTH_CLIENT_ID="$(sed -n 's/^OAUTH_CLIENT_ID=//p' <<<"$boot")"
  AGORA_LIVE_MASTODON_OAUTH_CLIENT_SECRET="$(sed -n 's/^OAUTH_CLIENT_SECRET=//p' <<<"$boot")"
  export AGORA_LIVE_MASTODON_ADMIN_TOKEN AGORA_LIVE_MASTODON_APP_TOKEN AGORA_LIVE_MASTODON_PEOPLE
  export AGORA_LIVE_ZULIP_URL="http://localhost:${LIVE_LOCAL_ZULIP_PORT:-58100}"
  wait_zulip
  boot="$("$ROOT/infra/live-local/zulip/bootstrap.sh" "$("${COMPOSE[@]}" ps -q zulip)" 2>/dev/null)" || true
  AGORA_LIVE_ZULIP_BOT_EMAIL="$(sed -n 's/^BOT_EMAIL=//p' <<<"$boot")"
  AGORA_LIVE_ZULIP_BOT_KEY="$(sed -n 's/^BOT_KEY=//p' <<<"$boot")"
  AGORA_LIVE_ZULIP_ADMIN_EMAIL="$(sed -n 's/^ADMIN_EMAIL=//p' <<<"$boot")"
  AGORA_LIVE_ZULIP_ADMIN_KEY="$(sed -n 's/^ADMIN_KEY=//p' <<<"$boot")"
  export AGORA_LIVE_ZULIP_BOT_EMAIL AGORA_LIVE_ZULIP_BOT_KEY AGORA_LIVE_ZULIP_ADMIN_EMAIL AGORA_LIVE_ZULIP_ADMIN_KEY
  [ -n "$AGORA_LIVE_ZULIP_BOT_KEY" ] || echo "WARN: Zulip bootstrap failed; tests/live/test_zulip_live.py will skip"
  brand
  export AGORA_LIVE_MASTODON_OAUTH_CLIENT_ID AGORA_LIVE_MASTODON_OAUTH_CLIENT_SECRET
  echo "== migrations on Postgres/pgvector"
  fresh_db agora_migrations
  AGORA_TEST_MIGRATIONS_URL="$PG_BASE/agora_migrations" "$PY/pytest" tests/core/test_migrations.py -q -p no:warnings \
    || failed+=("migrations")

  echo "== backend suite on Postgres/pgvector, one folder at a time (one process for all uses ~5 GB RAM)"
  for dir in tests/*/; do
    name="$(basename "$dir")"
    [ "$name" = "__pycache__" ] && continue
    fresh_db agora_suite
    # timeout: a test that leaves a transaction open blocks the next TRUNCATE on Postgres forever.
    if ! AGORA_TEST_DATABASE_URL="$PG_BASE/agora_suite" timeout 900 "$PY/pytest" "$dir" -q -p no:warnings >"/tmp/live-local-$name.log" 2>&1; then
      failed+=("$name")
      tail -n 15 "/tmp/live-local-$name.log"
    fi
    echo "$name: $(tail -n 1 "/tmp/live-local-$name.log")"
  done

  echo "== one worker pass against a migrated database"
  fresh_db agora_worker
  if AGORA_DATABASE_URL="$PG_BASE/agora_worker" "$PY/alembic" upgrade head >/tmp/live-local-worker.log 2>&1 \
     && AGORA_DATABASE_URL="$PG_BASE/agora_worker" "$PY/python" -m agora.worker --once >>/tmp/live-local-worker.log 2>&1 \
     && ! grep -q "'error'" /tmp/live-local-worker.log; then
    grep "^{" /tmp/live-local-worker.log || true
  else
    failed+=("worker"); tail -n 30 /tmp/live-local-worker.log
  fi

  if [ ${#failed[@]} -gt 0 ]; then echo "FAILED: ${failed[*]}"; return 1; fi
  echo "live-local: all green"
}

case "${1:-all}" in
  up) up ;;
  down) down ;;
  test) run_tests ;;
  brand) brand ;;
  all) up; trap down EXIT; run_tests ;;
  *) echo "usage: $0 up|test|brand|down|all" >&2; exit 2 ;;
esac
