#!/usr/bin/env bash
# Live proof that the chat and feed engines reach Agora (docs/DEFECTS.md LIVE-040..043), on the running live-local stack
# (scripts/live_local.sh up). Harness only, throwaway data:
#   1. fresh database agora_events_live in the stack's Postgres, migrated with alembic
#   2. the chat engine's outgoing-webhook bot "Agora Hooks" -> http://api.agora.internal:8000/v1/bridge/zulip/events
#      (the engine's URL check needs a dotted host name, hence the network alias)
#   3. the Agora API from this checkout in a container on the stack network (image agora-api:dev, source mounted)
#   4. tests/live/test_engine_events_live.py with the env it needs
# Usage: scripts/live_events.sh            (leaves the API container agora-events-api running; `docker rm -f` it after)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE=(docker compose -f "$ROOT/infra/live-local/compose.yml")
PY="$ROOT/services/.venv/bin"
NET="${LIVE_LOCAL_NETWORK:-agora-live-local_default}"
Z="http://localhost:${LIVE_LOCAL_ZULIP_PORT:-58100}"
API_PORT="${LIVE_EVENTS_API_PORT:-58210}"
DB_HOST_URL="postgresql+psycopg://agora:agora-test-only@127.0.0.1:${LIVE_LOCAL_PG_PORT:-55433}/agora_events_live"

docker rm -f agora-events-api >/dev/null 2>&1 || true  # it holds a connection to the database
"${COMPOSE[@]}" exec -T db psql -v ON_ERROR_STOP=1 -U agora -d agora -c "DROP DATABASE IF EXISTS agora_events_live" \
  -c "CREATE DATABASE agora_events_live" >/dev/null
(cd "$ROOT/services" && AGORA_DATABASE_URL="$DB_HOST_URL" "$PY/alembic" upgrade head >/dev/null)

boot="$("$ROOT/infra/live-local/zulip/bootstrap.sh" "$("${COMPOSE[@]}" ps -q zulip)" 2>/dev/null)"
BOT_EMAIL="$(sed -n 's/^BOT_EMAIL=//p' <<<"$boot")"; BOT_KEY="$(sed -n 's/^BOT_KEY=//p' <<<"$boot")"
ADMIN_EMAIL="$(sed -n 's/^ADMIN_EMAIL=//p' <<<"$boot")"; ADMIN_KEY="$(sed -n 's/^ADMIN_KEY=//p' <<<"$boot")"

hook_info() {
  curl -s -u "$ADMIN_EMAIL:$ADMIN_KEY" "$Z/api/v1/register" --data-urlencode 'fetch_event_types=["realm_bot"]' \
    --data-urlencode 'event_types=["realm_bot"]' | python3 -c '
import json, sys
bots = [b for b in json.load(sys.stdin)["realm_bots"] if b["full_name"] == "Agora Hooks" and b.get("services")]
print(bots[0]["email"], bots[0]["services"][0]["token"]) if bots else print("")'
}
if [ -z "$(hook_info)" ]; then
  curl -sf -u "$ADMIN_EMAIL:$ADMIN_KEY" "$Z/api/v1/bots" --data-urlencode full_name="Agora Hooks" \
    --data-urlencode short_name=agora-hooks --data-urlencode bot_type=3 --data-urlencode interface_type=1 \
    --data-urlencode 'payload_url="http://api.agora.internal:8000/v1/bridge/zulip/events"' >/dev/null
fi
read -r HOOK_EMAIL HOOK_TOKEN <<<"$(hook_info)"

docker run -d --name agora-events-api --network "$NET" --network-alias api.agora.internal -p "127.0.0.1:${API_PORT}:8000" \
  -v "$ROOT/services:/src:ro" -e PYTHONPATH=/src -w /tmp \
  -e AGORA_DATABASE_URL=postgresql+psycopg://agora:agora-test-only@db:5432/agora_events_live -e AGORA_DEV_AUTH=1 \
  -e AGORA_ZULIP_URL=http://zulip-edge -e AGORA_ZULIP_BOT_EMAIL="$BOT_EMAIL" -e AGORA_ZULIP_BOT_API_KEY="$BOT_KEY" \
  -e AGORA_ZULIP_ADMIN_EMAIL="$ADMIN_EMAIL" -e AGORA_ZULIP_ADMIN_API_KEY="$ADMIN_KEY" \
  -e AGORA_ZULIP_WEBHOOK_TOKEN="$HOOK_TOKEN" -e AGORA_ZULIP_WEBHOOK_BOT_EMAIL="$HOOK_EMAIL" \
  --entrypoint python agora-api:dev -m uvicorn agora.main:app --host 0.0.0.0 --port 8000 >/dev/null
for _ in $(seq 1 30); do docker logs agora-events-api 2>&1 | grep -q "startup complete" && break; sleep 1; done

mboot="$("${COMPOSE[@]}" exec -T mastodon-web bin/rails runner /harness/bootstrap.rb 2>/dev/null)"
export AGORA_LIVE_ZULIP_URL="$Z" AGORA_LIVE_ZULIP_BOT_EMAIL="$BOT_EMAIL" AGORA_LIVE_ZULIP_BOT_KEY="$BOT_KEY" \
  AGORA_LIVE_ZULIP_ADMIN_EMAIL="$ADMIN_EMAIL" AGORA_LIVE_ZULIP_ADMIN_KEY="$ADMIN_KEY" AGORA_LIVE_ZULIP_HOOK_EMAIL="$HOOK_EMAIL" \
  AGORA_LIVE_AGORA_API_URL="http://127.0.0.1:${API_PORT}" AGORA_LIVE_AGORA_DB_URL="$DB_HOST_URL" \
  AGORA_LIVE_MASTODON_URL="http://localhost:${LIVE_LOCAL_MASTODON_PORT:-58090}" \
  AGORA_LIVE_MASTODON_ADMIN_TOKEN="$(sed -n 's/^ADMIN_TOKEN=//p' <<<"$mboot")" \
  AGORA_LIVE_MASTODON_PEOPLE="$(sed -n 's/^PEOPLE=//p' <<<"$mboot")"
cd "$ROOT/services" && "$PY/pytest" tests/live/test_engine_events_live.py -q -p no:cacheprovider -rs
