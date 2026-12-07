#!/usr/bin/env bash
# Shared helpers for the Agora backup scripts. Source it; do not execute. UNTESTED against real servers.
set -euo pipefail
umask 077

: "${BACKUP_ENV:=/etc/agora/backup.env}"
# shellcheck disable=SC1090
[ -r "$BACKUP_ENV" ] && . "$BACKUP_ENV"

need() { command -v "$1" >/dev/null 2>&1 || { echo "missing tool: $1" >&2; exit 2; }; }
require_var() { [ -n "${!1:-}" ] || { echo "missing setting: $1 (see backup.env.example)" >&2; exit 2; }; }

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" >&2; }

# age recipient flags from AGE_RECIPIENTS (comma separated). Refuses to run without a recipient: an unencrypted
# stream must never reach the repository.
age_args() {
  require_var AGE_RECIPIENTS
  local r out=()
  IFS=',' read -r -a recips <<<"$AGE_RECIPIENTS"
  for r in "${recips[@]}"; do
    case "$r" in age1*) out+=(-r "$r") ;; *) echo "bad age recipient (must start with age1)" >&2; exit 2 ;; esac
  done
  printf '%s\n' "${out[@]}"
}

# stream_to_restic <tag> <filename>: stdin -> age -> restic --stdin (restic adds its own encryption).
stream_to_restic() {
  local tag="$1" name="$2"
  mapfile -t args < <(age_args)
  age "${args[@]}" | restic backup --stdin --stdin-filename "$name" --tag "$tag" --host agora-prod
}

# write_metric <job> : records the success time for Prometheus (alert BackupTooOld, threshold 26h).
write_metric() {
  local job="$1"
  [ -n "${METRICS_DIR:-}" ] || return 0
  mkdir -p "$METRICS_DIR"
  local tmp; tmp="$(mktemp "$METRICS_DIR/.agora_backup_${job}.XXXXXX")"
  {
    echo "# TYPE agora_backup_last_success_timestamp_seconds gauge"
    echo "agora_backup_last_success_timestamp_seconds{job=\"$job\"} $(date +%s)"
  } >"$tmp"
  chmod 0644 "$tmp"
  mv "$tmp" "$METRICS_DIR/agora_backup_${job}.prom"
}

dc() { docker compose -p "${COMPOSE_PROJECT:-agora}" -f "${COMPOSE_FILE:?}" "$@"; }
