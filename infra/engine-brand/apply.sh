#!/usr/bin/env bash
# Idempotent: applies every Agora admin setting the two UNMODIFIED engines offer, in one go. Safe to re-run any time
# (after an engine restart, upgrade or a fresh organization). Edge rules and mounted overrides are not applied here
# (they are configuration files; see README.md); this script only talks to the engines' own admin interfaces.
#   1. infra/branding/scripts/apply-chat.sh  (theme lane: organization name, description, icon)
#   2. scripts/zulip_apply.py                (this lane: logo = plain-text wordmark, mail settings, channel/topic names)
#   3. infra/branding/scripts/apply-feed.sh  (theme lane: site title, descriptions, custom CSS, favicon/app icon/thumbnail)
#   4. feed mascot upload                    (this lane: SiteUpload "mascot" = empty image, via `bin/rails runner`)
# Env (defaults = live-local harness): ZULIP_URL, ZULIP_HOST, ZULIP_EMAIL, ZULIP_API_KEY (owner; harness: read from the
# container), ZULIP_CONTAINER, MASTODON_CONTAINER. Production: export ZULIP_URL=https://chat.<domain> ZULIP_HOST=""
# ZULIP_EMAIL/ZULIP_API_KEY of an owner and MASTODON_CONTAINER=<compose project>-mastodon-web-1.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(cd "$HERE/../.." && pwd)"
export ZULIP_URL="${ZULIP_URL:-http://localhost:${LIVE_LOCAL_ZULIP_PORT:-58100}}"
export ZULIP_HOST="${ZULIP_HOST-chat.localhost}"
ZC="${ZULIP_CONTAINER:-agora-live-local-zulip-1}"; MC="${MASTODON_CONTAINER:-agora-live-local-mastodon-web-1}"
rc=0

if [ -z "${ZULIP_API_KEY:-}" ]; then  # harness only: the bootstrap owner's key, read with the management shell
  out="$(docker exec "$ZC" sudo -u zulip /home/zulip/deployments/current/manage.py shell -c '
from zerver.models import UserProfile, Realm
r = Realm.objects.get(string_id="")
u = UserProfile.objects.filter(realm=r, is_bot=False, role=100, is_active=True).first()
print("CRED", u.delivery_email, u.api_key)' 2>/dev/null | grep '^CRED' || true)"
  export ZULIP_EMAIL="$(echo "$out" | cut -d' ' -f2)" ZULIP_API_KEY="$(echo "$out" | cut -d' ' -f3)"
fi
if [ -n "${ZULIP_API_KEY:-}" ]; then
  "$ROOT/infra/branding/scripts/apply-chat.sh" || { echo "WARN: infra/branding apply-chat.sh failed" >&2; rc=1; }
  ASSETS="$HERE/assets" python3 "$HERE/scripts/zulip_apply.py" || rc=1
else
  echo "WARN: no chat engine owner credentials; chat settings skipped" >&2; rc=1
fi

if docker inspect "$MC" >/dev/null 2>&1; then
  "$ROOT/infra/branding/scripts/apply-feed.sh" "$MC" || { echo "WARN: infra/branding apply-feed.sh failed" >&2; rc=1; }
  docker exec "$MC" mkdir -p /tmp/agora-engine-brand
  docker cp "$HERE/assets/blank.png" "$MC:/tmp/agora-engine-brand/blank.png"
  docker exec -i "$MC" bin/rails runner '
f = "/tmp/agora-engine-brand/blank.png"
up = SiteUpload.find_or_initialize_by(var: "mascot")
if up.persisted? && up.file_file_size == File.size(f)
  puts "  ok  feed mascot already the empty image"
else
  up.update!(file: File.open(f))
  Rails.cache.clear
  puts "  ok  feed mascot set to the empty image"
end' || rc=1
else
  echo "WARN: feed engine container $MC not found; feed settings skipped" >&2; rc=1
fi
exit $rc
