#!/usr/bin/env bash
# Idempotent: sets the chat engine's (Zulip) organization name, description, icon and logo through its own REST admin API
# (PATCH /api/v1/realm, POST /api/v1/realm/icon, POST /api/v1/realm/logo day + night). Needs an organization owner's credentials; no engine code is touched.
#   ZULIP_URL        base URL reachable from here        (default http://localhost:58100)
#   ZULIP_HOST       Host header the engine expects       (default chat.localhost; the harness edge sets the same)
#   ZULIP_EMAIL / ZULIP_API_KEY   an owner's credentials. Harness only, if unset: read the owner's key with the
#                                  management shell inside container ZULIP_CONTAINER (default agora-live-local-zulip-1).
# The portico logo / "Powered by" / <title> / favicon are NOT realm settings: those are covered at the edge, see
# edge/README section in ../README.md and edge/zulip-brand.conf.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
url="${ZULIP_URL:-http://localhost:58100}"; host="${ZULIP_HOST-chat.localhost}"  # empty = no Host override (production URL)
name="${AGORA_NAME:-Agora}"; desc="${AGORA_DESCRIPTION:-Agora}"
if [ -z "${ZULIP_API_KEY:-}" ]; then
  ctr="${ZULIP_CONTAINER:-agora-live-local-zulip-1}"
  out="$(docker exec "$ctr" sudo -u zulip /home/zulip/deployments/current/manage.py shell -c '
from zerver.models import UserProfile, Realm
r = Realm.objects.get(string_id="")
u = UserProfile.objects.filter(realm=r, is_bot=False, role=100, is_active=True).first()
print("CRED", u.delivery_email, u.api_key)' 2>/dev/null | grep '^CRED')"
  ZULIP_EMAIL="$(echo "$out" | cut -d' ' -f2)"; ZULIP_API_KEY="$(echo "$out" | cut -d' ' -f3)"
fi
hdr=(); [ -n "$host" ] && hdr=(-H "Host: $host")
api() { curl -sS -u "$ZULIP_EMAIL:$ZULIP_API_KEY" "${hdr[@]}" "$@"; }
cur="$(api "$url/api/v1/server_settings" | python3 -c 'import sys,json;d=json.load(sys.stdin);print(d["realm_name"])')"
api -X PATCH "$url/api/v1/realm" --data-urlencode "name=$name" --data-urlencode "description=$desc" >/dev/null
api -X POST "$url/api/v1/realm/icon" -F "file=@$here/assets/agora-icon-512.png" >/dev/null
# Organization logo (shown by Zulip in emails/portico where the css wordmark does not reach): the mark, for day and night.
for night in false true; do
  api -X POST "$url/api/v1/realm/logo" -F "night=$night" -F "file=@$here/assets/agora-icon-512.png" >/dev/null
done
echo "chat branding applied: realm name '$name' (was '$cur'), description, icon, logo (day + night)"
