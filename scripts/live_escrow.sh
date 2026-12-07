#!/usr/bin/env bash
# Live proof of the escrow web flow (card + Bitcoin) and the review-736d350 round-2 fixes (web/e2e/escrow.live.mjs) on
# the running live-local stack plus the throwaway money stack (scripts/live_money.sh: Bitcoin Core regtest, stripe-mock).
# Uses scripts/live_web.sh with its own container, database and ports, and a third Keycloak member (the arbiter).
# Harness only: worthless regtest coins, stripe-mock (no Stripe account), throwaway data.
# Usage: scripts/live_escrow.sh [all|up|e2e|down]   (all = money up, web up, e2e, web down, money down)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export LIVE_WEB_NAME="${LIVE_ESCROW_NAME:-agora-review2-api}" LIVE_WEB_DB="${LIVE_ESCROW_DB:-agora_review2}"
export LIVE_WEB_STATE="${LIVE_ESCROW_STATE_DIR:-/tmp/agora-review2}"
export LIVE_WEB_API_PORT="${LIVE_ESCROW_API_PORT:-58710}" LIVE_WEB_PORT="${LIVE_ESCROW_WEB_PORT:-58700}"
export LIVE_WEB_E2E="$ROOT/web/e2e/escrow.live.mjs" LIVE_WEB_SHOTS="${LIVE_WEB_SHOTS:-$LIVE_WEB_STATE/shots}"
export LIVE_ESCROW_STATE="$LIVE_WEB_STATE/btc" LIVE_ESCROW_BTC_RPC="http://127.0.0.1:${LIVE_MONEY_BTC_RPC_PORT:-58201}"
export LIVE_ESCROW_HELPER="$ROOT/scripts/live_escrow_helper.py" LIVE_ESCROW_PY="$ROOT/services/.venv/bin/python"
export NODE_PATH="${NODE_PATH:-$(npm root -g)}"
MONEY_NET="agora-live-money_default"
EMBIT="$("$ROOT/services/.venv/bin/python" -c 'import embit, os; print(os.path.dirname(os.path.dirname(embit.__file__)))')"
KC="http://localhost:${LIVE_LOCAL_KC_PORT:-58080}"
# The API container reaches the money stack by service name (connected to its network below). The fee address is a
# regtest address of the harness miner wallet (filled in by `up`). embit (the PSBT library) comes from the venv.
api_env() {
  local fee="$1"
  echo "AGORA_ESCROW_CARD_PROVIDER=stripe AGORA_ESCROW_STRIPE_SECRET_KEY=sk_test_123 \
AGORA_ESCROW_STRIPE_WEBHOOK_SECRET=whsec_test_only_not_a_secret AGORA_ESCROW_STRIPE_API_BASE=http://stripe-mock:12111 \
AGORA_ESCROW_CHAIN_PROVIDER=bitcoin_core AGORA_ESCROW_BTC_RPC_URL=http://bitcoind:18443 AGORA_ESCROW_BTC_RPC_USER=agora \
AGORA_ESCROW_BTC_RPC_PASSWORD=regtest-only-not-a-secret AGORA_ESCROW_BTC_NETWORK=regtest AGORA_ESCROW_BTC_MIN_CONF=1 \
AGORA_ESCROW_BTC_WALLET=agora-review2-watch AGORA_ESCROW_BTC_FEE_ADDRESS=$fee PYTHONPATH=/src:/embit"
}

third_member() {
  local tok
  tok="$(curl -sf "$KC/realms/master/protocol/openid-connect/token" -d grant_type=password -d client_id=admin-cli \
    -d username=admin -d password=admin-test-only | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')"
  curl -s -o /dev/null -X POST -H "Authorization: Bearer $tok" -H "Content-Type: application/json" \
    "$KC/admin/realms/agora/users" --data '{"username":"review2-cy","email":"review2-cy@agora-test.example","emailVerified":true,
    "enabled":true,"firstName":"Cy","lastName":"Arbiter","credentials":[{"type":"password","value":"weblive-test-only-1","temporary":false}]}'
}

up() {
  local fee
  rm -rf "$LIVE_ESCROW_STATE"
  fee="$("$LIVE_ESCROW_PY" "$LIVE_ESCROW_HELPER" keygen fee | python3 -c 'import json,sys; print(json.load(sys.stdin)["payout_address"])')"
  export LIVE_WEB_API_ENV
  LIVE_WEB_API_ENV="$(api_env "$fee")"
  LIVE_WEB_EXTRA_MOUNT="$EMBIT/embit:/embit/embit:ro" "$ROOT/scripts/live_web.sh" up  # only the embit package
  docker network connect "$MONEY_NET" "$LIVE_WEB_NAME" 2>/dev/null || true
  third_member
}

case "${1:-all}" in
  up) up ;;
  e2e) "$ROOT/scripts/live_web.sh" e2e ;;
  down) "$ROOT/scripts/live_web.sh" down ;;
  all)
    "$ROOT/scripts/live_money.sh" up
    trap '"$ROOT/scripts/live_web.sh" down; "$ROOT/scripts/live_money.sh" down' EXIT
    up
    "$ROOT/scripts/live_web.sh" e2e ;;
  *) echo "usage: $0 [all|up|e2e|down]" >&2; exit 2 ;;
esac
