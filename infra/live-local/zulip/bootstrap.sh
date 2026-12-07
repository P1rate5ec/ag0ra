#!/usr/bin/env bash
# Harness only: bootstrap the throwaway live-local Zulip (idempotent). Creates the root-domain organization "Agora"
# with an owner, then the bridge bot (realm administrator + can_create_users), and prints BOT_EMAIL=... BOT_KEY=..., plus
# ADMIN_EMAIL=... ADMIN_KEY=... of a human realm admin (Zulip refuses bot credentials on /bots).
# Usage: infra/live-local/zulip/bootstrap.sh [container]   (default agora-live-local-zulip-1)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
C="${1:-agora-live-local-zulip-1}"
MANAGE=(docker exec -i -u zulip "$C" /home/zulip/deployments/current/manage.py)

if ! "${MANAGE[@]}" list_realms 2>/dev/null | grep -q "Agora"; then
  docker exec -u zulip "$C" sh -c 'echo owner-test-only-password > /tmp/agora-owner-pw'
  "${MANAGE[@]}" create_realm --string-id "" --password-file /tmp/agora-owner-pw --automated \
    "Agora" owner@agora-test.example "Agora Owner" >&2
fi
"${MANAGE[@]}" shell < "$HERE/bootstrap.py" | grep -E '^(BOT|ADMIN)_(EMAIL|KEY)='
