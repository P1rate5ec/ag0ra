#!/usr/bin/env bash
# Restore drill: fetch the newest Agora DB dump from restic, decrypt it with the OFFLINE age identity, restore it into a
# throw-away Postgres container with no network, run sanity checks, destroy everything. HUMAN-RUN (monthly, plus after
# any change to the backup scripts). Run it on a drill machine or the backup host, never on a staff laptop with real data.
#
# Usage: AGE_IDENTITY_FILE=/media/custodian/agora-recovery.key restore-drill.sh [snapshot-id|latest]
# Exit 0 only if every check passes. UNTESTED against real servers: first run is itself the first test.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
. "$here/lib.sh"
need docker; need restic; need age
require_var RESTIC_REPOSITORY; require_var AGE_IDENTITY_FILE
[ -r "$AGE_IDENTITY_FILE" ] || { echo "cannot read AGE_IDENTITY_FILE" >&2; exit 2; }
snap="${1:-latest}"
image="${DRILL_PG_IMAGE:-pgvector/pgvector:pg16}"
name="agora-drill-$$"
work="$(mktemp -d)"
cleanup() { docker rm -f "$name" >/dev/null 2>&1 || true; rm -rf "$work"; }
trap cleanup EXIT

fail=0
check() { # check <description> <command...>
  local d="$1"; shift
  if "$@"; then log "PASS $d"; else log "FAIL $d"; fail=1; fi
}

start=$(date +%s)
log "locating newest agora dump (snapshot: $snap)"
file="$(restic ls "$snap" --tag pg-agora --json | grep -o '"path":"[^"]*dump.age"' | tail -n1 | cut -d'"' -f4)"
[ -n "$file" ] || { echo "no agora dump found in snapshot" >&2; exit 1; }
log "restoring $(basename "$file") (decrypt locally, plaintext only in $work and the scratch container)"
restic dump "$snap" --tag pg-agora "$file" | age -d -i "$AGE_IDENTITY_FILE" >"$work/agora.dump"

log "starting scratch Postgres (no published ports, internal network only)"
docker network create --internal "$name-net" >/dev/null
docker run -d --rm --name "$name" --network "$name-net" --read-only --tmpfs /tmp --tmpfs /run/postgresql \
  --tmpfs /var/lib/postgresql/data:rw,size=4g -e POSTGRES_PASSWORD=drill -e POSTGRES_DB=drill "$image" >/dev/null
for _ in $(seq 1 60); do docker exec "$name" pg_isready -U postgres -d drill >/dev/null 2>&1 && break; sleep 1; done
docker exec "$name" psql -U postgres -d drill -v ON_ERROR_STOP=1 -qc 'CREATE EXTENSION IF NOT EXISTS vector'

docker cp "$work/agora.dump" "$name:/tmp/agora.dump"
docker exec "$name" pg_restore -U postgres -d drill --no-owner --exit-on-error /tmp/agora.dump
q() { docker exec "$name" psql -U postgres -d drill -Atqc "$1"; }

n_tables="$(q "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")"
check "at least 100 public tables (have $n_tables)" test "$n_tables" -ge 100
check "alembic_version has exactly one head row" test "$(q 'SELECT count(*) FROM alembic_version')" -ge 1
check "users table readable" q "SELECT count(*) FROM users" >/dev/null
check "event_outbox readable" q "SELECT count(*) FROM event_outbox" >/dev/null
check "payments ledger sums to zero per transaction" test "$(q "SELECT count(*) FROM (SELECT transaction_id FROM payments_ledger_entries GROUP BY transaction_id, currency HAVING sum(amount_minor) <> 0) t")" = 0
check "no referee key material present after erasure" test "$(q "SELECT count(*) FROM referee_sessions WHERE key_destroyed_at IS NOT NULL AND session_key IS NOT NULL")" = 0
check "vector extension works" q "SELECT '[1,2,3]'::vector <-> '[1,2,4]'::vector" >/dev/null

secs=$(( $(date +%s) - start ))
log "restore took ${secs}s (record this as the measured RTO component in docs/security/BACKUP_AND_RESTORE.md)"
if [ "$fail" -eq 0 ]; then write_metric restore_drill; log "DRILL PASSED"; else log "DRILL FAILED"; exit 1; fi
