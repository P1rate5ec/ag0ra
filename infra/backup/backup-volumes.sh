#!/usr/bin/env bash
# Encrypted archives of file data: chat engine data (settings, secrets, local uploads), MinIO objects, Caddy state.
# tar -> age -> restic. No restic-level deduplication (age output is random); acceptable for the small volumes, see
# BACKUP_AND_RESTORE.md for the object-store alternative. UNTESTED against real servers.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
. "$here/lib.sh"
need docker; need restic; need age; need tar
require_var RESTIC_REPOSITORY; require_var BACKUP_VOLUMES

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
ensure_repo  # the volumes timer may be the first job ever to reach a new repository
for vol in $BACKUP_VOLUMES; do
  mp="$(docker volume inspect -f '{{ .Mountpoint }}' "$vol")"
  [ -d "$mp" ] || { echo "volume $vol not found" >&2; exit 1; }
  log "volume $vol"
  # --numeric-owner keeps ids for a faithful restore; the mountpoint is root-readable only.
  tar --numeric-owner -C "$mp" -cf - . | stream_to_restic "vol-$vol" "$vol-$stamp.tar.age"
done

write_metric volumes
log "volume backup complete"
