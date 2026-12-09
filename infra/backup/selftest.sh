#!/usr/bin/env bash
# Backup + restore self-test against a THROW-AWAY database (third-pass audit N19). Safe on any Docker host, including
# the test server: it starts its own compose project (agora-bkptest-<pid>) with only agora-db, a local restic repository
# and a fresh age key in a temp folder, and removes all of it at the end. It never touches the real database, the real
# repository or the offline recovery key.
#
#   1. fresh agora-db volume (init-agora.sh runs) -> real schema (alembic upgrade head) -> 25 sample users
#   2. backup-postgres.sh on an EMPTY repository (first run: repo init, backup role made usable), then a second run
#   3. restore-drill.sh on the newest snapshot (DRILL_MIN_USERS=25)  -> must pass
#   4. restore-drill.sh with DRILL_MIN_USERS=26                      -> must FAIL (the drill can tell a bad restore)
#   5. backup-postgres.sh with a wrong repository password           -> must fail and must not write the success metric
#
# Usage (from anywhere): infra/backup/selftest.sh
#   SELFTEST_ALEMBIC   command that runs migrations with AGORA_DATABASE_URL set, e.g.
#                      "env PYTHONPATH=services services/.venv/bin/alembic -c services/alembic.ini upgrade head"
#                      (run from the repo root). Unset: `docker compose run --rm migrate` (builds the API image).
# Exit 0 only if every step behaves as expected.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
infra="$(cd "$here/.." && pwd)"
for t in docker restic age age-keygen; do command -v "$t" >/dev/null || { echo "missing tool: $t" >&2; exit 2; }; done

work="$(mktemp -d)"; chmod 700 "$work"
proj="agora-bkptest-$$"
export COMPOSE_ENV_FILES="$work/env"
dcs() { docker compose -p "$proj" -f "$infra/docker-compose.yml" "$@"; }
cleanup() { dcs --profile core down -v >/dev/null 2>&1 || true; rm -rf "$work"; }
trap cleanup EXIT
say() { printf '== %s\n' "$*"; }
ok=1
expect() { # expect <0|1> <description> <command...>: 0 = must succeed, 1 = must fail
  local want="$1" d="$2" rc=0; shift 2
  "$@" >"$work/last.log" 2>&1 || rc=$?
  if { [ "$want" = 0 ] && [ "$rc" = 0 ]; } || { [ "$want" = 1 ] && [ "$rc" != 0 ]; }; then say "PASS $d"
  else say "FAIL $d (exit $rc)"; tail -n 20 "$work/last.log"; ok=0; fi
}

rnd() { head -c 18 /dev/urandom | base64 | tr -d '/+='; }
sed -e "s/^AGORA_DB_PASSWORD=.*/AGORA_DB_PASSWORD=$(rnd)/" -e "s/^KC_DB_PASSWORD=.*/KC_DB_PASSWORD=$(rnd)/" \
  "$infra/.env.example" >"$work/env"
mkdir -p "$work/repo" "$work/metrics"
age-keygen -o "$work/drill.key" 2>"$work/pub.txt"
rnd >"$work/restic.pass"; echo "wrong-password" >"$work/wrong.pass"
echo "agora-db:5432:*:agora_backup:$(rnd)" >"$work/pgpass"
chmod 600 "$work"/*.pass "$work/pgpass" "$work/drill.key"
cat >"$work/backup.env" <<EOF
RESTIC_REPOSITORY=$work/repo
RESTIC_PASSWORD_FILE=$work/restic.pass
AGE_RECIPIENTS=$(grep -o 'age1[0-9a-z]*' "$work/pub.txt")
COMPOSE_FILE=$infra/docker-compose.yml
COMPOSE_PROJECT=$proj
AGORA_DB_NAME=$(sed -n 's/^AGORA_DB_NAME=//p' "$work/env")
AGORA_DB_BACKUP_USER=agora_backup
AGORA_KC_DB_NAME=$(sed -n 's/^KC_DB_NAME=//p' "$work/env")
PGPASSFILE=$work/pgpass
METRICS_DIR=$work/metrics
BACKUP_HOST_TAG=selftest
EOF
sed "s#^RESTIC_PASSWORD_FILE=.*#RESTIC_PASSWORD_FILE=$work/wrong.pass#" "$work/backup.env" >"$work/backup-wrong.env"
db="$(sed -n 's/^AGORA_DB_NAME=//p' "$work/env")"; dbu="$(sed -n 's/^AGORA_DB_USER=//p' "$work/env")"

say "throw-away database ($proj)"
dcs --profile core up -d --wait agora-db >/dev/null 2>&1
# The healthcheck can pass while the image's init phase still runs a socket-only server: wait for TCP on 127.0.0.1.
for _ in $(seq 1 60); do dcs exec -T agora-db pg_isready -h 127.0.0.1 -q && break; sleep 1; done
if [ -n "${SELFTEST_ALEMBIC:-}" ]; then
  ip="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$proj-agora-db-1")"
  pw="$(sed -n 's/^AGORA_DB_PASSWORD=//p' "$work/env")"
  AGORA_DATABASE_URL="postgresql+psycopg://$dbu:$pw@$ip:5432/$db" bash -c "$SELFTEST_ALEMBIC" >"$work/migrate.log" 2>&1 \
    || { tail -n 20 "$work/migrate.log"; exit 1; }
else
  dcs --profile core run --rm migrate >"$work/migrate.log" 2>&1 || { tail -n 20 "$work/migrate.log"; exit 1; }
fi
dcs exec -T agora-db psql -U "$dbu" -d "$db" -qc "INSERT INTO users (id, display_name, status, is_admin, is_agent,
  adult_confirmed, age_checked, created_at, updated_at) SELECT 'selftest-' || g, 'Selftest ' || g, 'active', false, false,
  true, true, now(), now() FROM generate_series(1, 25) g" >/dev/null
# No Keycloak here: one probe table stands in for its schema, so the drill's sign-in database check has something to find.
dcs exec -T agora-db psql -U "$dbu" -d "$(sed -n 's/^KC_DB_NAME=//p' "$work/env")" -qc \
  "CREATE TABLE selftest_probe (x int); INSERT INTO selftest_probe VALUES (1)" >/dev/null

export BACKUP_ENV="$work/backup.env"
expect 0 "first backup on an empty repository" bash "$here/backup-postgres.sh"
expect 0 "second backup (idempotent role/repo setup)" bash "$here/backup-postgres.sh"
expect 0 "success metric written" test -s "$work/metrics/agora_backup_postgres.prom"
expect 0 "restore drill passes" env DRILL_MIN_USERS=25 AGE_IDENTITY_FILE="$work/drill.key" bash "$here/restore-drill.sh"
expect 1 "restore drill notices missing rows" env DRILL_MIN_USERS=26 AGE_IDENTITY_FILE="$work/drill.key" bash "$here/restore-drill.sh"
rm -f "$work/metrics/agora_backup_postgres.prom"
expect 1 "wrong repository password fails" env BACKUP_ENV="$work/backup-wrong.env" bash "$here/backup-postgres.sh"
expect 1 "no success metric after a failed run" test -e "$work/metrics/agora_backup_postgres.prom"

if [ "$ok" = 1 ]; then say "SELFTEST PASSED"; else say "SELFTEST FAILED"; exit 1; fi
