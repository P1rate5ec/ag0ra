#!/bin/sh
# Runs once on first start of the Agora Postgres volume. Enables pgvector and creates Keycloak's own database.
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE EXTENSION IF NOT EXISTS vector;
CREATE ROLE ${KC_DB_USER} LOGIN PASSWORD '${KC_DB_PASSWORD}';
CREATE DATABASE ${KC_DB_NAME} OWNER ${KC_DB_USER};
SQL
