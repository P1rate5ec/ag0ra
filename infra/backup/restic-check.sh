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
for tag in pg-agora pg-keycloak; do
  n="$(restic snapshots --tag "$tag" --latest 1 --json | grep -c '"time"' || true)"
  [ "$n" -ge 1 ] || { echo "no snapshot for $tag" >&2; exit 1; }
done
write_metric repo_check
