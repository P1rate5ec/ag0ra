#!/usr/bin/env bash
# Live harness for the workspaces lane: MinIO (S3 storage), Headscale + a real Tailscale client (mesh) and
# cloud-init's schema validator, in throwaway containers on 127.0.0.1 (project agora-live-ws, ports 58300-58399,
# tmpfs storage). Never touches agora-live-local-* containers. No accounts, no credentials, no network beyond
# Docker Hub (images) and Ubuntu's apt mirror (validator image build).
#   scripts/live_workspaces.sh up     start MinIO, Headscale, tailscaled; build the validator image
#   scripts/live_workspaces.sh test   run the live tests (+ the workspaces/houseexam stand-in suites)
#   scripts/live_workspaces.sh down   stop and delete everything
#   scripts/live_workspaces.sh all    up, test, down (down runs even if tests fail)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE=(docker compose -f "$ROOT/infra/live-local/workspaces.yml")
PY="$ROOT/services/.venv/bin"
S3_PORT=58300
HS_PORT=58310

up() {
  "${COMPOSE[@]}" --profile tools build cloudinit
  "${COMPOSE[@]}" up -d --wait minio
  "${COMPOSE[@]}" up -d headscale tailnode
  for _ in $(seq 1 60); do
    curl -sf -m 2 "http://127.0.0.1:${HS_PORT}/health" >/dev/null && return 0
    sleep 1
  done
  echo "headscale did not become healthy" >&2
  "${COMPOSE[@]}" logs headscale | tail -20 >&2
  return 1
}

down() { "${COMPOSE[@]}" --profile tools down -v --remove-orphans; }

run_tests() {
  local hs_key node
  hs_key="$("${COMPOSE[@]}" exec -T headscale /ko-app/headscale apikeys create --expiration 2h | tail -1)"
  node="$("${COMPOSE[@]}" ps -q tailnode)"
  node="$(docker inspect --format '{{.Name}}' "$node" | sed 's#^/##')"
  cd "$ROOT/services"
  AGORA_LIVE_WS_S3_ENDPOINT="http://127.0.0.1:${S3_PORT}" \
  AGORA_LIVE_WS_S3_ACCESS_KEY=agora-ws-test \
  AGORA_LIVE_WS_S3_SECRET_KEY=agora-ws-test-only-secret \
  AGORA_LIVE_WS_HEADSCALE_URL="http://127.0.0.1:${HS_PORT}" \
  AGORA_LIVE_WS_HEADSCALE_API_KEY="$hs_key" \
  AGORA_LIVE_WS_LOGIN_SERVER=http://headscale:8080 \
  AGORA_LIVE_WS_TAILNODE="$node" \
  AGORA_LIVE_WS_CLOUDINIT_IMAGE=agora-live-ws/cloud-init:local \
    "$PY/pytest" -q -rs tests/workspaces/test_live_storage.py tests/workspaces/test_live_headscale.py \
      tests/workspaces/test_live_cloud_init.py
  "$PY/pytest" -q tests/workspaces tests/houseexam
}

case "${1:-all}" in
  up) up ;;
  test) run_tests ;;
  down) down ;;
  all) trap down EXIT; up; run_tests ;;
  *) echo "usage: $0 up|test|down|all" >&2; exit 2 ;;
esac
