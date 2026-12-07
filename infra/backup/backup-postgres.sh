#!/usr/bin/env bash
# Encrypted logical backups of the four Postgres databases: pg_dump custom format -> age -> restic (append-only repo).
# Usage: backup-postgres.sh    (root, from the systemd timer). UNTESTED against real servers (see BACKUP_AND_RESTORE.md).
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
. "$here/lib.sh"
need docker; need restic; need age
require_var RESTIC_REPOSITORY; require_var AGORA_DB_NAME; require_var AGORA_DB_BACKUP_USER

stamp="$(date -u +%Y%m%dT%H%M%SZ)"

# 1. Agora application database (role agora_backup: pg_read_all_data, no write). Password from PGPASSFILE on the host
#    is passed into the container as an env var read from that file, never on a command line.
dump_agora() {
  local db="$1" pw
  pw="$(cut -d: -f5- "${PGPASSFILE:-/etc/agora/pgpass}" | head -n1)"
  dc exec -T -e PGPASSWORD="$pw" agora-db \
    pg_dump -U "$AGORA_DB_BACKUP_USER" -Fc --no-owner --no-privileges "$db"
}
log "agora db"
dump_agora "$AGORA_DB_NAME" | stream_to_restic "pg-agora" "agora-$stamp.dump.age"
log "keycloak db"
dump_agora "${AGORA_KC_DB_NAME:-keycloak}" | stream_to_restic "pg-keycloak" "keycloak-$stamp.dump.age"

# 2. Chat engine and feed engine databases live in their own Postgres containers (unmodified upstream images).
#    pg_dump runs inside the container with the container's own superuser over the local socket.
if dc ps --services --status running | grep -qx zulip-db; then
  log "chat engine db"
  dc exec -T zulip-db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc --no-owner "$POSTGRES_DB"' \
    | stream_to_restic "pg-chat" "chat-$stamp.dump.age"
fi
if dc ps --services --status running | grep -qx mastodon-db; then
  log "feed engine db"
  dc exec -T mastodon-db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc --no-owner "$POSTGRES_DB"' \
    | stream_to_restic "pg-feed" "feed-$stamp.dump.age"
fi

# pipefail aborts before this line if any dump or upload failed (a truncated dump must not count as success).
write_metric postgres
log "postgres backup complete"
