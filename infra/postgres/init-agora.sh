#!/bin/sh
# Runs once on first start of the Agora Postgres volume. Enables pgvector, creates Keycloak's own database and the
# read-only backup role.
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE EXTENSION IF NOT EXISTS vector;
CREATE ROLE ${KC_DB_USER} LOGIN PASSWORD '${KC_DB_PASSWORD}';
CREATE DATABASE ${KC_DB_NAME} OWNER ${KC_DB_USER};
-- Read-only backup role (third-pass audit N19), without a password and NOLOGIN here: infra/backup/backup-postgres.sh
-- sets LOGIN and the password from the backup host's pgpass file before its first dump (so no backup secret has to
-- reach the database container's environment). INHERIT so pg_read_all_data is usable by pg_dump.
CREATE ROLE agora_backup NOLOGIN INHERIT CONNECTION LIMIT 2;
GRANT pg_read_all_data TO agora_backup WITH INHERIT TRUE;
GRANT CONNECT ON DATABASE ${KC_DB_NAME} TO agora_backup;
SQL
