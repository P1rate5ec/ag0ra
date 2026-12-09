#!/usr/bin/env bash
# Weekly repository integrity check plus a freshness assertion per tag. Does not decrypt payloads (no age key here).
# Prunes NOTHING: with an append-only repository, forgetting and pruning happen on the backup host (see backup-host/).
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
. "$here/lib.sh"
need restic
require_var RESTIC_REPOSITORY

restic check --read-data-subset=5%
# Each tag must have a snapshot younger than BACKUP_MAX_AGE_HOURS (default 26 = nightly plus 2h grace), so a host
# without Prometheus (the test server) still gets a failing unit, and its OnFailure notice, when backups stop.
max_age=$(( ${BACKUP_MAX_AGE_HOURS:-26} * 3600 ))
for tag in pg-agora pg-keycloak; do
  t="$(restic snapshots --tag "$tag" --latest 1 --json | grep -o '"time":"[^"]*"' | tail -n1 | cut -d'"' -f4)"
  [ -n "$t" ] || { echo "no snapshot for $tag" >&2; exit 1; }
  age_s=$(( $(date +%s) - $(date -d "$t" +%s) ))
  [ "$age_s" -le "$max_age" ] || { echo "newest $tag snapshot is $((age_s / 3600))h old" >&2; exit 1; }
done
write_metric repo_check
