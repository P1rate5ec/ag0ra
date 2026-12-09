#!/usr/bin/env bash
# Live proof of the web app against the REAL Agora API on the running live-local stack (scripts/live_local.sh up).
# Harness only, throwaway data, nothing public:
#   1. fresh database agora_weblive in the stack's Postgres, migrated with alembic
#   2. chat engine bootstrap (bridge bot + admin), feed engine bootstrap (admin token) and an OAuth app for Agora whose
#      redirect is this API's /v1/account/feed/callback
#   3. Keycloak: the agora-web client also accepts the web app on http://localhost:$WEB_PORT; two test members
#   4. the Agora API from this checkout in a container (agora-weblive-api by default, image agora-api:dev, source mounted) with
#      Keycloak tokens (no dev auth), the real chat and feed engines and CORS for the web app
#   5. the web app (web/: npm run build && npm start) on http://localhost:$WEB_PORT, mock mode OFF, OIDC to Keycloak
#   6. web/e2e/mvp.live.mjs: Playwright walks the MVP loop as both members and writes screenshots to $SHOTS
# Parallel runs: LIVE_WEB_NAME, LIVE_WEB_DB, LIVE_WEB_API_PORT, LIVE_WEB_PORT, LIVE_WEB_STATE, LIVE_WEB_API_ENV, LIVE_WEB_E2E,
# LIVE_WEB_EXTRA_MOUNT.
# Usage: scripts/live_web.sh            up + e2e, leaves API and web running
#        scripts/live_web.sh reset      fresh database under the running API (run before repeating the e2e)
#        scripts/live_web.sh up         only bring up API + web (then open the e2e yourself)
#        scripts/live_web.sh e2e        only the Playwright walk (API + web already up)
#        scripts/live_web.sh down       stop the API container and the web server (the live-local stack stays)
# The browser-facing names of the engines are https://chat.localhost and https://social.localhost (the realm's
# redirect URIs, as in production). The e2e maps them to the harness edges; a manual browser needs the same mapping.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE=(docker compose -f "$ROOT/infra/live-local/compose.yml")
PY="$ROOT/services/.venv/bin"
NET="${LIVE_LOCAL_NETWORK:-agora-live-local_default}"
KC="http://localhost:${LIVE_LOCAL_KC_PORT:-58080}"
Z="http://localhost:${LIVE_LOCAL_ZULIP_PORT:-58100}"
M="http://localhost:${LIVE_LOCAL_MASTODON_PORT:-58090}"
API_PORT="${LIVE_WEB_API_PORT:-58510}"
WEB_PORT="${LIVE_WEB_PORT:-58500}"
API="http://localhost:${API_PORT}"
WEB="http://localhost:${WEB_PORT}"
DB="${LIVE_WEB_DB:-agora_weblive}"
NAME="${LIVE_WEB_NAME:-agora-weblive-api}"  # API container
E2E="${LIVE_WEB_E2E:-$ROOT/web/e2e/mvp.live.mjs}"
# Extra API settings, space separated KEY=VALUE (e.g. feature flags: "AGORA_FLAG_FOLKLORE=1 AGORA_FLAG_LABREFS=1").
read -r -a EXTRA_ENV <<<"${LIVE_WEB_API_ENV:-}"
EXTRA=()
for kv in "${EXTRA_ENV[@]}"; do EXTRA+=(-e "$kv"); done
# Optional extra read-only mount for the API container, "host:container[:ro]" (e.g. a library missing from the image).
[ -n "${LIVE_WEB_EXTRA_MOUNT:-}" ] && EXTRA+=(-v "$LIVE_WEB_EXTRA_MOUNT")
DB_HOST_URL="postgresql+psycopg://agora:agora-test-only@127.0.0.1:${LIVE_LOCAL_PG_PORT:-55433}/${DB}"
STATE="${LIVE_WEB_STATE:-/tmp/agora-weblive}"
SHOTS="${LIVE_WEB_SHOTS:-/mnt/project-files/agora-web-live}"
PASSWORD="weblive-test-only-1"
mkdir -p "$STATE"

kc_admin() {
  curl -sf "$KC/realms/master/protocol/openid-connect/token" -d grant_type=password -d client_id=admin-cli \
    -d username=admin -d password=admin-test-only | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}

keycloak() {  # web client accepts this origin; two members (idempotent)
  local tok cid
  tok="$(kc_admin)"
  cid="$(curl -sf -H "Authorization: Bearer $tok" "$KC/admin/realms/agora/clients?clientId=agora-web" \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["id"])')"
  curl -sf -H "Authorization: Bearer $tok" "$KC/admin/realms/agora/clients/$cid" | WEB="$WEB" python3 -c '
import json, os, sys
c = json.load(sys.stdin); web = os.environ["WEB"]
c["redirectUris"] = sorted(set(c.get("redirectUris", [])) | {web + "/*"})
c["webOrigins"] = sorted(set(c.get("webOrigins", [])) | {web})
a = c.setdefault("attributes", {})
uris = set(filter(None, a.get("post.logout.redirect.uris", "").split("##"))) | {web + "/*"}
a["post.logout.redirect.uris"] = "##".join(sorted(uris))
print(json.dumps(c))' >"$STATE/client.json"
  curl -sf -X PUT -H "Authorization: Bearer $tok" -H "Content-Type: application/json" \
    "$KC/admin/realms/agora/clients/$cid" --data @"$STATE/client.json"
  for who in ada:Ada:Lovelace bea:Bea:Okafor; do
    IFS=: read -r u first last <<<"$who"
    curl -s -o /dev/null -X POST -H "Authorization: Bearer $tok" -H "Content-Type: application/json" \
      "$KC/admin/realms/agora/users" --data "{\"username\":\"weblive-$u\",\"email\":\"weblive-$u@agora-test.example\",
      \"emailVerified\":true,\"enabled\":true,\"firstName\":\"$first\",\"lastName\":\"$last\",
      \"credentials\":[{\"type\":\"password\",\"value\":\"$PASSWORD\",\"temporary\":false}]}"
  done
}

up() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true  # it holds a connection to the database
  "${COMPOSE[@]}" exec -T db psql -v ON_ERROR_STOP=1 -U agora -d agora -c "DROP DATABASE IF EXISTS $DB" \
    -c "CREATE DATABASE $DB" >/dev/null
  (cd "$ROOT/services" && AGORA_DATABASE_URL="$DB_HOST_URL" "$PY/alembic" upgrade head >/dev/null)

  local boot mboot app
  boot="$("$ROOT/infra/live-local/zulip/bootstrap.sh" "$("${COMPOSE[@]}" ps -q zulip)" 2>/dev/null)"
  # The script is passed inline (not /harness/bootstrap.rb) so it also works when the running stack was started from
  # another checkout whose bind-mounted harness folder no longer exists.
  mboot="$("${COMPOSE[@]}" exec -T mastodon-web bin/rails runner "$(cat "$ROOT/infra/live-local/mastodon/bootstrap.rb")" 2>/dev/null)"
  # Agora's OAuth app on the feed engine for THIS API's callback (bootstrap.rb's app is for port 8000).
  app="$("${COMPOSE[@]}" exec -T mastodon-web bin/rails runner "
    a = Doorkeeper::Application.find_or_create_by!(name: 'Agora web (harness)') { |x|
      x.redirect_uri = '$API/v1/account/feed/callback'; x.scopes = 'read write' }
    a.update!(redirect_uri: '$API/v1/account/feed/callback', scopes: 'read write')
    puts \"OAUTH_CLIENT_ID=#{a.uid}\"; puts \"OAUTH_CLIENT_SECRET=#{a.secret}\"" 2>/dev/null)"
  keycloak

  docker run -d --name "$NAME" --network "$NET" -p "127.0.0.1:${API_PORT}:8000" \
    -v "$ROOT/services:/src:ro" -e PYTHONPATH=/src -w /tmp \
    -e AGORA_DATABASE_URL="postgresql+psycopg://agora:agora-test-only@db:5432/$DB" \
    -e AGORA_REDIS_URL=redis://redis:6379/5 \
    -e AGORA_PUBLIC_BASE_URL="$API" -e AGORA_CORS_ORIGINS="$WEB" \
    -e AGORA_OIDC_ISSUER="$KC/realms/agora" \
    -e AGORA_OIDC_JWKS_URL=http://keycloak:8080/realms/agora/protocol/openid-connect/certs \
    -e AGORA_ZULIP_URL=http://zulip-edge \
    -e AGORA_ZULIP_BOT_EMAIL="$(sed -n 's/^BOT_EMAIL=//p' <<<"$boot")" \
    -e AGORA_ZULIP_BOT_API_KEY="$(sed -n 's/^BOT_KEY=//p' <<<"$boot")" \
    -e AGORA_ZULIP_ADMIN_EMAIL="$(sed -n 's/^ADMIN_EMAIL=//p' <<<"$boot")" \
    -e AGORA_ZULIP_ADMIN_API_KEY="$(sed -n 's/^ADMIN_KEY=//p' <<<"$boot")" \
    -e AGORA_MASTODON_URL=http://mastodon-edge -e AGORA_MASTODON_PUBLIC_URL=https://social.localhost \
    -e AGORA_MASTODON_ADMIN_TOKEN="$(sed -n 's/^ADMIN_TOKEN=//p' <<<"$mboot")" \
    -e AGORA_MASTODON_OAUTH_CLIENT_ID="$(sed -n 's/^OAUTH_CLIENT_ID=//p' <<<"$app")" \
    -e AGORA_MASTODON_OAUTH_CLIENT_SECRET="$(sed -n 's/^OAUTH_CLIENT_SECRET=//p' <<<"$app")" \
    -e AGORA_FEED_LINK_DONE_URL="$WEB/" \
    "${EXTRA[@]}" --entrypoint python agora-api:dev -m uvicorn agora.main:app --host 0.0.0.0 --port 8000 >/dev/null
  for _ in $(seq 1 60); do curl -sf "$API/healthz" >/dev/null 2>&1 && break; sleep 1; done
  curl -sf "$API/healthz" >/dev/null || { docker logs "$NAME" | tail -30; exit 1; }

  web_down
  cd "$ROOT/web"
  export NEXT_PUBLIC_API_URL="$API" NEXT_PUBLIC_API_MOCK=0 NEXT_PUBLIC_DEV_AUTH=0 \
    NEXT_PUBLIC_OIDC_ISSUER="$KC/realms/agora" NEXT_PUBLIC_OIDC_CLIENT_ID=agora-web \
    NEXT_PUBLIC_CHAT_URL=https://chat.localhost NEXT_PUBLIC_SOCIAL_URL=https://social.localhost
  [ -d node_modules ] || npm ci >/dev/null
  if [ "${LIVE_WEB_DEV:-0}" = 1 ]; then  # hot reload while fixing things
    nohup npx next dev -p "$WEB_PORT" >"$STATE/web.log" 2>&1 &
  else
    npm run build >"$STATE/build.log" 2>&1 || { tail -30 "$STATE/build.log"; exit 1; }
    nohup npx next start -p "$WEB_PORT" >"$STATE/web.log" 2>&1 &
  fi
  echo $! >"$STATE/web.pid"
  for _ in $(seq 1 60); do curl -sf "$WEB/signin" >/dev/null 2>&1 && break; sleep 1; done
  curl -sf "$WEB/signin" >/dev/null || { tail -30 "$STATE/web.log"; exit 1; }
  echo "web $WEB  api $API  keycloak $KC (weblive-ada / weblive-bea, password $PASSWORD)"
}

e2e() {
  mkdir -p "$SHOTS"
  AGORA_LIVE_WEB_URL="$WEB" AGORA_LIVE_API_URL="$API" AGORA_LIVE_KEYCLOAK_URL="$KC" AGORA_LIVE_ZULIP_EDGE="$Z" \
    AGORA_LIVE_MASTODON_EDGE="$M" AGORA_LIVE_WEB_PASSWORD="$PASSWORD" AGORA_LIVE_WEB_SHOTS="$SHOTS" \
    node "$E2E"
}

web_down() {
  if [ -f "$STATE/web.pid" ]; then kill "$(cat "$STATE/web.pid")" 2>/dev/null || true; rm -f "$STATE/web.pid"; fi
  pkill -f "next (start|dev) -p $WEB_PORT" 2>/dev/null || true
  fuser -k "${WEB_PORT}/tcp" >/dev/null 2>&1 || true  # the next-server child outlives npx
}

down() { web_down; docker rm -f "$NAME" >/dev/null 2>&1 || true; }

case "${1:-all}" in
  up) up ;;
  reset)  # fresh database for the running API (between e2e runs)
    docker stop "$NAME" >/dev/null
    "${COMPOSE[@]}" exec -T db psql -v ON_ERROR_STOP=1 -U agora -d agora -c "DROP DATABASE IF EXISTS $DB" \
      -c "CREATE DATABASE $DB" >/dev/null
    (cd "$ROOT/services" && AGORA_DATABASE_URL="$DB_HOST_URL" "$PY/alembic" upgrade head >/dev/null)
    docker start "$NAME" >/dev/null
    for _ in $(seq 1 60); do curl -sf "$API/healthz" >/dev/null 2>&1 && break; sleep 1; done ;;
  e2e) e2e ;;
  down) down ;;
  all) up; e2e ;;
  *) echo "usage: $0 [all|up|e2e|down]" >&2; exit 2 ;;
esac
