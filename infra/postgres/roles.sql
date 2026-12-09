-- Per-service Postgres identities for the Agora database. DESIGN + CONFIG, NEVER RUN against a real server.
-- Written 2026-12-06 from the table list in services/agora/**/models.py; not executed anywhere (no Postgres here).
-- Design rationale and the row-level-security plan: docs/security/DATABASE.md.
--
-- Run as the bootstrap superuser, once per environment, AFTER the first `alembic upgrade head` run by agora_migrate:
--   psql -v ON_ERROR_STOP=1 -d "$AGORA_DB_NAME" \
--        -v migrate_password="$M" -v api_password="$A" -v worker_password="$W" \
--        -v backup_password="$B" -v payments_password="$P" -v workspace_password="$K" -v analytics_password="$R" -f roles.sql
-- Passwords come from the secret store, one per role (docs/security/CREDENTIALS.md); this file holds none.
-- Idempotent: safe to re-run after every migration (GRANTs are repeated; default privileges cover new tables).
--
-- Model
--   agora_migrate   owns every table and runs Alembic (DDL). Used only by the one-shot `migrate` service.
--   agora_api       public API: DML on app tables; NO DDL; no DELETE/UPDATE on append-only evidence tables.
--   agora_worker    periodic worker: DML on app tables except money and workspace-provider tables.
--   agora_payments  payments/escrow worker: DML on payments_* and escrow_*, read on identity tables.
--   agora_workspace workspace worker: DML on workspaces_*, read on identity tables.
--   agora_backup    pg_read_all_data for pg_dump only (infra/backup/backup-postgres.sh).
--   agora_analytics read-only on a de-identified view schema only (never base tables).
-- Transitional: while `api`/`worker` still run money and workspace jobs (docs/security/CREDENTIALS.md), the section
-- "TRANSITIONAL" grants them what the code needs today; delete it when the split-workers profile is the default.

\set ON_ERROR_STOP on

-- ---------------------------------------------------------------- roles
SELECT format('CREATE ROLE %I LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L', r.name, r.pw)
FROM (VALUES ('agora_migrate', :'migrate_password'), ('agora_api', :'api_password'), ('agora_worker', :'worker_password'),
             ('agora_payments', :'payments_password'), ('agora_workspace', :'workspace_password'),
             ('agora_analytics', :'analytics_password'), ('agora_backup', :'backup_password')) AS r(name, pw)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r.name)
\gexec

-- Keep passwords in step with the secret store on re-run.
SELECT format('ALTER ROLE %I PASSWORD %L', r.name, r.pw)
FROM (VALUES ('agora_migrate', :'migrate_password'), ('agora_api', :'api_password'), ('agora_worker', :'worker_password'),
             ('agora_payments', :'payments_password'), ('agora_workspace', :'workspace_password'),
             ('agora_analytics', :'analytics_password'), ('agora_backup', :'backup_password')) AS r(name, pw)
\gexec

-- Connection ceilings so one compromised or runaway service cannot starve the others.
ALTER ROLE agora_api CONNECTION LIMIT 40;
ALTER ROLE agora_worker CONNECTION LIMIT 10;
ALTER ROLE agora_payments CONNECTION LIMIT 5;
ALTER ROLE agora_workspace CONNECTION LIMIT 5;
ALTER ROLE agora_migrate CONNECTION LIMIT 2;
ALTER ROLE agora_backup CONNECTION LIMIT 2;
-- agora_backup: read-only for pg_dump (infra/backup). It reads everything, including sealed ciphertext, so its
-- password lives only on the production host's backup unit (0600) and in the secret store.
-- WITH INHERIT TRUE (PG16): the roles above are NOINHERIT, and a NOINHERIT member cannot use pg_read_all_data without
-- SET ROLE, so pg_dump failed with "permission denied for table alembic_version" (reproduced 2026-12-07, third-pass
-- audit N19). infra/backup/backup-postgres.sh also creates/fixes this role itself before every dump.
ALTER ROLE agora_backup INHERIT;
GRANT pg_read_all_data TO agora_backup WITH INHERIT TRUE;
ALTER ROLE agora_analytics CONNECTION LIMIT 3;
ALTER ROLE agora_analytics SET statement_timeout = '30s';
ALTER ROLE agora_api SET statement_timeout = '30s';
ALTER ROLE agora_api SET idle_in_transaction_session_timeout = '30s';

-- ---------------------------------------------------------------- database and schema
DO $$ BEGIN EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database()); END $$;
DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO agora_migrate, agora_api, agora_worker, agora_payments, agora_workspace, agora_analytics, agora_backup', current_database()); END $$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO agora_api, agora_worker, agora_payments, agora_workspace;
GRANT USAGE, CREATE ON SCHEMA public TO agora_migrate;

-- Tables are owned by agora_migrate. If the first migration ran as the bootstrap user, hand ownership over:
--   REASSIGN OWNED BY <bootstrap_user> TO agora_migrate;   (run once by hand, review first)
-- New tables created by Alembic inherit these grants through default privileges.
ALTER DEFAULT PRIVILEGES FOR ROLE agora_migrate IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO agora_api;
ALTER DEFAULT PRIVILEGES FOR ROLE agora_migrate IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO agora_api, agora_worker, agora_payments, agora_workspace;

-- ---------------------------------------------------------------- per-role table grants (idempotent)
-- Reset first so a table removed from a group loses the privilege on re-run.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM agora_api, agora_worker, agora_payments, agora_workspace, agora_analytics;

-- Group definitions: names are prefixes, matching the module-prefixed table naming rule in CLAUDE.md.
CREATE TEMP TABLE _grp (tbl text PRIMARY KEY, grp text NOT NULL);
INSERT INTO _grp
SELECT c.relname,
  CASE
    WHEN c.relname LIKE 'payments\_%' OR c.relname LIKE 'escrow\_%' THEN 'money'
    WHEN c.relname LIKE 'workspaces\_%' THEN 'workspace'
    WHEN c.relname IN ('vault_keys','vault_entries','vault_shares','securemsg_devices','securemsg_messages',
                       'securemsg_deliveries','referee_sessions','referee_secrets') THEN 'sealed'
    ELSE 'app'
  END
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r','p') AND c.relname <> 'alembic_version';

-- Append-only evidence: INSERT and SELECT only for every service role (only agora_migrate may alter or purge).
-- Verify each against the code before enabling: a table whose service code UPDATEs rows must be taken off this list.
CREATE TEMP TABLE _append_only (tbl text PRIMARY KEY);
INSERT INTO _append_only VALUES ('payments_ledger_entries'),('escrow_events'),('referee_audit'),('vault_access_log'),
  ('tripwire_hits'),('byoagent_audit'),('workspaces_events'),('seal_chain'),('event_log');

DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT tbl, grp FROM _grp LOOP
    -- api: everything (transitional) except the append-only restriction below.
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO agora_api', r.tbl);
    -- worker: app + sealed; money and workspace tables only through the transitional grant below.
    IF r.grp IN ('app','sealed') THEN
      EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO agora_worker', r.tbl);
    END IF;
    IF r.grp = 'money' THEN
      EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO agora_payments', r.tbl);
    END IF;
    IF r.grp = 'workspace' THEN
      EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO agora_workspace', r.tbl);
    END IF;
  END LOOP;
  -- Identity and plumbing tables every worker needs (read) and the outbox (insert/update).
  FOR r IN SELECT unnest(ARRAY['users','groups','group_members']) AS tbl LOOP
    EXECUTE format('GRANT SELECT ON %I TO agora_payments, agora_workspace', r.tbl);
  END LOOP;
  FOR r IN SELECT unnest(ARRAY['event_outbox','core_job_runs']) AS tbl LOOP
    EXECUTE format('GRANT SELECT, INSERT, UPDATE ON %I TO agora_payments, agora_workspace', r.tbl);
  END LOOP;
  -- Append-only tables: strip UPDATE/DELETE/TRUNCATE from every service role.
  FOR r IN SELECT a.tbl FROM _append_only a JOIN _grp g USING (tbl) LOOP
    EXECUTE format('REVOKE UPDATE, DELETE, TRUNCATE ON %I FROM agora_api, agora_worker, agora_payments, agora_workspace', r.tbl);
  END LOOP;
END $$;

-- ---------------------------------------------------------------- TRANSITIONAL (delete when split-workers is on)
-- The single `worker` still runs payments.run_daily, escrow.tick and workspaces.tick (docs/security/CREDENTIALS.md).
DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT tbl FROM _grp WHERE grp IN ('money','workspace') LOOP
    EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO agora_worker', r.tbl);
  END LOOP;
  FOR r IN SELECT a.tbl FROM _append_only a JOIN _grp g USING (tbl) LOOP
    EXECUTE format('REVOKE UPDATE, DELETE, TRUNCATE ON %I FROM agora_worker', r.tbl);
  END LOOP;
END $$;

-- ---------------------------------------------------------------- analytics: de-identified views only
-- No base-table access. Views carry counts and coarse dimensions only (no user ids, no text, no sealed tables);
-- add views here one at a time, each reviewed against THREAT_MODEL section 2. Example (counts per day):
CREATE SCHEMA IF NOT EXISTS analytics AUTHORIZATION agora_migrate;
GRANT USAGE ON SCHEMA analytics TO agora_analytics;
ALTER DEFAULT PRIVILEGES FOR ROLE agora_migrate IN SCHEMA analytics GRANT SELECT ON TABLES TO agora_analytics;
-- CREATE VIEW analytics.signups_per_day AS
--   SELECT date_trunc('day', created_at) AS day, count(*) AS n FROM public.users GROUP BY 1;   (run as agora_migrate)
REVOKE ALL ON SCHEMA public FROM agora_analytics;

-- ---------------------------------------------------------------- sanity checks (no output when healthy)
-- 1. No service role may own tables, be superuser or bypass RLS.
SELECT 'FAIL: privileged service role ' || rolname FROM pg_roles
WHERE rolname IN ('agora_api','agora_worker','agora_payments','agora_workspace','agora_analytics')
  AND (rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls OR rolreplication);
-- 2. agora_analytics must hold nothing in public.
SELECT 'FAIL: analytics can read public.' || table_name FROM information_schema.role_table_grants
WHERE grantee = 'agora_analytics' AND table_schema = 'public';
