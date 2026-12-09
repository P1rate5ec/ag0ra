#!/usr/bin/env bash
# Harness only: prepares one throwaway member ("brandcheck") on Keycloak, the chat engine and the feed engine, then runs
# check.mjs, which signs that member into both engines in a real browser and asserts no engine name is visible.
#   infra/engine-brand/check.sh [label]     label = screenshot prefix (default "after"), e.g. "before"
#   CHECK_USER=<name> picks another throwaway member (a brand-new one sees the first-login and welcome flows).
# Env: LIVE_LOCAL_KC_PORT / LIVE_LOCAL_ZULIP_PORT / LIVE_LOCAL_MASTODON_PORT, ENGINE_BRAND_SHOTS (screenshot folder).
# Idempotent; never touches volumes; the engines stay up.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(cd "$HERE/../.." && pwd)"
KC="http://localhost:${LIVE_LOCAL_KC_PORT:-58080}"
ZEDGE="http://localhost:${LIVE_LOCAL_ZULIP_PORT:-58100}"
MEDGE="http://localhost:${LIVE_LOCAL_MASTODON_PORT:-58090}"
ZC="${ZULIP_CONTAINER:-agora-live-local-zulip-1}"; MC="${MASTODON_CONTAINER:-agora-live-local-mastodon-web-1}"
USERNAME="${CHECK_USER:-brandcheck}"; EMAIL="$USERNAME@agora-test.example"; PASSWORD=brandcheck-test-only-1

# 1. Keycloak member (409 when it exists already is fine)
tok="$(curl -sf "$KC/realms/master/protocol/openid-connect/token" -d grant_type=password -d client_id=admin-cli \
  -d username=admin -d password=admin-test-only | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')"
curl -s -o /dev/null -X POST -H "Authorization: Bearer $tok" -H "Content-Type: application/json" \
  "$KC/admin/realms/agora/users" --data "{\"username\":\"$USERNAME\",\"email\":\"$EMAIL\",\"emailVerified\":true,
  \"enabled\":true,\"firstName\":\"Brand\",\"lastName\":\"Check\",
  \"credentials\":[{\"type\":\"password\",\"value\":\"$PASSWORD\",\"temporary\":false}]}"

# 2. Chat user (Agora pre-creates chat users; SSO has auto_signup off), a channel with a message, a DM
boot="$("$ROOT/infra/live-local/zulip/bootstrap.sh" "$ZC" 2>/dev/null)"
BOT="$(sed -n 's/^BOT_EMAIL=//p' <<<"$boot"):$(sed -n 's/^BOT_KEY=//p' <<<"$boot")"
z() { curl -s -u "$BOT" -H "Host: chat.localhost" "$@"; }
z -X POST "$ZEDGE/api/v1/users" --data-urlencode "email=$EMAIL" --data-urlencode "password=$(openssl rand -hex 16)" \
  --data-urlencode "full_name=Brand Check" >/dev/null
uid="$(z "$ZEDGE/api/v1/users/$EMAIL" | python3 -c 'import json,sys; print(json.load(sys.stdin)["user"]["user_id"])')"
z -X POST "$ZEDGE/api/v1/users/me/subscriptions" --data-urlencode 'subscriptions=[{"name":"brand-check"}]' \
  --data-urlencode "principals=[$uid]" >/dev/null
z -X POST "$ZEDGE/api/v1/messages" -d type=stream --data-urlencode to=brand-check -d topic=hello \
  --data-urlencode "content=A channel message for the branding check." >/dev/null
z -X POST "$ZEDGE/api/v1/messages" -d type=private --data-urlencode "to=[$uid]" \
  --data-urlencode "content=A direct message for the branding check." >/dev/null
cid="$(z "$ZEDGE/api/v1/get_stream_id?stream=brand-check" | python3 -c 'import json,sys; print(json.load(sys.stdin)["stream_id"])')"
botid="$(z "$ZEDGE/api/v1/users/me" | python3 -c 'import json,sys; print(json.load(sys.stdin)["user_id"])')"

# 3. Feed: an OAuth app nobody has authorized, so the consent page always shows
app="$(docker exec -i "$MC" bin/rails runner "
a = Doorkeeper::Application.find_or_create_by!(name: 'Agora') { |x|
  x.redirect_uri = 'http://localhost:8000/v1/account/feed/callback'; x.scopes = 'read write' }
puts \"CLIENT=#{a.uid}\"" 2>/dev/null | sed -n 's/^CLIENT=//p')"

cd "$HERE"
ENGINE_BRAND_LABEL="${1:-after}" KC="$KC" ZEDGE="$ZEDGE" MEDGE="$MEDGE" USERNAME="$USERNAME" PASSWORD="$PASSWORD" \
  CHAT_USER_ID="$uid" CHAT_CHANNEL_ID="$cid" CHAT_DM_ID="$botid" FEED_CLIENT_ID="$app" \
  SHOTS="${ENGINE_BRAND_SHOTS:-/mnt/project-files/agora-engine-brand}" node "$HERE/check.mjs"
