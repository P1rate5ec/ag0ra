#!/usr/bin/env bash
# Live proof of the fixed registry screens (web/e2e/forms.live.mjs) on the running live-local stack: scripts/live_web.sh
# with its own container, database and ports (agora-forms-api, agora_forms, 58610/58600), every feature flag on, and a
# third Keycloak member (forms-cy). Harness only, throwaway data.
# Usage: scripts/live_forms.sh [all|up|e2e|down]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export LIVE_WEB_NAME=agora-forms-api LIVE_WEB_DB=agora_forms LIVE_WEB_STATE=/tmp/agora-forms
export LIVE_WEB_API_PORT="${LIVE_FORMS_API_PORT:-58610}" LIVE_WEB_PORT="${LIVE_FORMS_WEB_PORT:-58600}"
export LIVE_WEB_E2E="$ROOT/web/e2e/forms.live.mjs" LIVE_WEB_SHOTS="${LIVE_WEB_SHOTS:-/tmp/agora-forms/shots}"
flags=""
for f in IFWEVANISH LOOKTHENPAY BLINDVALIDATION CLEANTITLE HUMANHAND IDEAMARKET COOPMODEL GRANTSHELF IP_TITLES RULEBOOKS \
  JOURNALS LABREFS FOLKLORE OUTSIDE_TESTERS; do flags+="AGORA_FLAG_$f=1 "; done
export LIVE_WEB_API_ENV="$flags"
KC="http://localhost:${LIVE_LOCAL_KC_PORT:-58080}"

third_member() {
  local tok
  tok="$(curl -sf "$KC/realms/master/protocol/openid-connect/token" -d grant_type=password -d client_id=admin-cli \
    -d username=admin -d password=admin-test-only | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')"
  curl -s -o /dev/null -X POST -H "Authorization: Bearer $tok" -H "Content-Type: application/json" \
    "$KC/admin/realms/agora/users" --data '{"username":"forms-cy","email":"forms-cy@agora-test.example","emailVerified":true,
    "enabled":true,"firstName":"Cy","lastName":"Test","credentials":[{"type":"password","value":"weblive-test-only-1","temporary":false}]}'
}

case "${1:-all}" in
  up) "$ROOT/scripts/live_web.sh" up; third_member ;;
  e2e) "$ROOT/scripts/live_web.sh" e2e ;;
  down) "$ROOT/scripts/live_web.sh" down ;;
  all) "$ROOT/scripts/live_web.sh" up; third_member; "$ROOT/scripts/live_web.sh" e2e ;;
  *) echo "usage: $0 [all|up|e2e|down]" >&2; exit 2 ;;
esac
