#!/usr/bin/env bash
# Money-rail harness: Bitcoin Core (regtest), stripe-mock and BTCPay Server + NBXplorer (regtest) in throwaway
# local containers (project agora-live-money, infra/live-local/money.yml). NO real money, accounts or keys:
# regtest coins are created locally and are worthless; stripe-mock needs no account. Never touches agora-live-local-*.
#   scripts/live_money.sh up      start the stack and wait until it answers
#   scripts/live_money.sh test    run the live money tests (tests/live/test_{bitcoin,stripe_mock,btcpay}_*_live.py)
#   scripts/live_money.sh down    stop and delete everything (containers and tmpfs data)
#   scripts/live_money.sh all     up, test, down (down runs even if tests fail)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE=(docker compose -f "$ROOT/infra/live-local/money.yml" -p agora-live-money --profile btcpay)
BTC_PORT="${LIVE_MONEY_BTC_RPC_PORT:-58201}"
STRIPE_PORT="${LIVE_MONEY_STRIPE_PORT:-58210}"
BTCPAY_PORT="${LIVE_MONEY_BTCPAY_PORT:-58220}"
# BTCPay posts webhooks to a receiver the test runs on the host's docker bridge address (not on 0.0.0.0)
LIVE_MONEY_HOOK_BIND="${LIVE_MONEY_HOOK_BIND:-$(docker network inspect bridge --format '{{range .IPAM.Config}}{{.Gateway}}{{end}}' 2>/dev/null || echo 172.17.0.1)}"
export LIVE_MONEY_HOOK_BIND

wait_url() {  # wait_url <name> <url> <tries>
  for _ in $(seq 1 "$3"); do
    curl -s -o /dev/null -m 3 "$2" && return 0
    sleep 2
  done
  echo "ERROR: $1 did not answer at $2" >&2
  return 1
}

up() {
  "${COMPOSE[@]}" up -d
  wait_url bitcoind "http://127.0.0.1:${BTC_PORT}/" 60
  wait_url stripe-mock "http://127.0.0.1:${STRIPE_PORT}/" 30
  for _ in $(seq 1 90); do  # BTCPay migrates its database and syncs NBXplorer on first boot
    curl -sf -m 3 "http://127.0.0.1:${BTCPAY_PORT}/api/v1/health" | grep -q '"synchronized":true' && return 0
    sleep 2
  done
  echo "ERROR: BTCPay did not report synchronized" >&2
  return 1
}

down() { "${COMPOSE[@]}" down -v --remove-orphans; }

run_tests() {
  cd "$ROOT/services"
  export AGORA_LIVE_BTC_RPC_URL="http://127.0.0.1:${BTC_PORT}"
  export AGORA_LIVE_BTC_RPC_USER=agora
  export AGORA_LIVE_BTC_RPC_PASSWORD=regtest-only-not-a-secret  # the throwaway regtest node's fixed test password
  export AGORA_LIVE_STRIPE_MOCK_URL="http://127.0.0.1:${STRIPE_PORT}"
  export AGORA_LIVE_BTCPAY_URL="http://127.0.0.1:${BTCPAY_PORT}"
  export AGORA_LIVE_BTCPAY_HOOK_BIND="$LIVE_MONEY_HOOK_BIND"
  export AGORA_LIVE_BTCPAY_HOOK_PORT="${LIVE_MONEY_HOOK_PORT:-58230}"
  .venv/bin/pytest -rA -p no:cacheprovider \
    tests/live/test_bitcoin_regtest_live.py tests/live/test_stripe_mock_live.py tests/live/test_btcpay_regtest_live.py
}

case "${1:-all}" in
  up) up ;;
  test) run_tests ;;
  down) down ;;
  all)
    trap down EXIT
    up
    run_tests
    ;;
  *) echo "usage: $0 up|test|down|all" >&2; exit 2 ;;
esac
