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
pgpass="${PGPASSFILE:-/etc/agora/pgpass}"
[ -r "$pgpass" ] || { echo "cannot read $pgpass (one line host:port:db:$AGORA_DB_BACKUP_USER:password, root 0600)" >&2; exit 2; }
# Exported, never on a command line: `docker compose exec -e PGPASSWORD` (no value) copies it from this environment.
PGPASSWORD="$(cut -d: -f5- "$pgpass" | head -n1)"; export PGPASSWORD
[ -n "$PGPASSWORD" ] || { echo "no password in $pgpass" >&2; exit 2; }

# 0. First-run prerequisites (third-pass audit N19: the first run failed on both). The repository is created if it
#    does not exist, and the read-only backup role is created or brought in step (password from the pgpass file)
#    by the database's bootstrap superuser over the container's local socket. Idempotent; runs every time so a
#    rotated password or a restored database heals itself. The SQL (with the password) goes over stdin only.
#    INHERIT matters: with NOINHERIT (infra/postgres/roles.sql before this fix) the role holds pg_read_all_data but
#    cannot use it, and pg_dump fails with "permission denied".
ensure_repo
ensure_backup_role() {
  local sq="'" dq="''"
  # psql variables, single quotes doubled (psql's own quoting); used below only as :'var' (literal) or %I/%L.
  psqlvar() { printf '%s %s %s\n' '\set' "$1" "'${2//$sq/$dq}'"; }
  {
    printf '%s\n' '\set ON_ERROR_STOP on'
    psqlvar u "$AGORA_DB_BACKUP_USER"; psqlvar pw "$PGPASSWORD"
    psqlvar db1 "$AGORA_DB_NAME"; psqlvar db2 "${AGORA_KC_DB_NAME:-keycloak}"
    cat <<'SQL'
SELECT format('CREATE ROLE %I LOGIN', :'u') WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'u') \gexec
SELECT format('ALTER ROLE %I LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2 PASSWORD %L', :'u', :'pw') \gexec
SELECT format('GRANT pg_read_all_data TO %I WITH INHERIT TRUE', :'u') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', d, :'u') FROM unnest(ARRAY[:'db1', :'db2']) AS d
 WHERE EXISTS (SELECT 1 FROM pg_database WHERE datname = d) \gexec
SQL
  } | dc exec -T agora-db sh -c 'exec psql -X -q -U "$POSTGRES_USER" -d "$POSTGRES_DB" >/dev/null'
}
log "backup role"
ensure_backup_role

# 1. Agora application database (role agora_backup: pg_read_all_data, no write).
dump_agora() {
  local db="$1"
  dc exec -T -e PGPASSWORD agora-db \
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
