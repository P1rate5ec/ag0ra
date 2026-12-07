#!/usr/bin/env bash
# Human-run on the backup host through the admin instance (127.0.0.1:8001). Applies the retention policy.
# Retention must stay in step with the privacy promise and KEYS_AND_ERASURE.md: see BACKUP_AND_RESTORE.md.
# Usage: RESTIC_REPOSITORY=rest:http://USER:ADMIN_PW@127.0.0.1:8001/USER/agora RESTIC_PASSWORD_FILE=... prune.sh
set -euo pipefail
: "${RESTIC_REPOSITORY:?}" "${RESTIC_PASSWORD_FILE:?}"
restic forget --group-by tags --keep-daily 14 --keep-weekly 8 --keep-monthly 3 --prune
restic check
