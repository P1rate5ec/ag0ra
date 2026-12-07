#!/usr/bin/env bash
# Live proof of the surveys and secure-messages screens (web/e2e/screens.live.mjs) on the running live-local stack:
# scripts/live_web.sh with its own container, database and ports (agora-screens-api, agora_screens, 58810/58800).
# Harness only, throwaway data. Usage: scripts/live_screens.sh [all|up|e2e|reset|down]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export LIVE_WEB_NAME=agora-screens-api LIVE_WEB_DB=agora_screens LIVE_WEB_STATE=/tmp/agora-screens
export LIVE_WEB_API_PORT="${LIVE_SCREENS_API_PORT:-58810}" LIVE_WEB_PORT="${LIVE_SCREENS_WEB_PORT:-58800}"
export LIVE_WEB_E2E="$ROOT/web/e2e/screens.live.mjs" LIVE_WEB_SHOTS="${LIVE_WEB_SHOTS:-/tmp/agora-screens/shots}"
case "${1:-all}" in
  up|e2e|down|reset) "$ROOT/scripts/live_web.sh" "$1" ;;
  all) "$ROOT/scripts/live_web.sh" up; "$ROOT/scripts/live_web.sh" e2e ;;
  *) echo "usage: $0 [all|up|e2e|reset|down]" >&2; exit 2 ;;
esac
