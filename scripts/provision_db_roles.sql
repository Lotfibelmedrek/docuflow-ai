-- Provision a least-privilege runtime role for the DocuFlow API.
--
-- Run as the database owner/migration role (e.g. "docuflow", or Neon's
-- "neondb_owner") after migrations. Never give this role superuser,
-- CREATEDB, CREATEROLE or ownership of schema objects; alembic/migrations keep
-- using the owner role (see the "migrate" service in compose.prod.yaml).
--
-- Usage:
--   psql -v ON_ERROR_STOP=1 -v app_user=docuflow_app \
--        -v app_password='<strong-password>' -v db_name=docuflow \
--        -f scripts/provision_db_roles.sql
--
-- Default privileges apply to tables/sequences created later by the role
-- running this script (the migration role).

SELECT format(
    'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS',
    :'app_user', :'app_password'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user')
\gexec

-- Managed PostgreSQL owners (for example Neon's neondb_owner) can have
-- CREATEROLE without SUPERUSER. PostgreSQL only lets superusers alter the
-- SUPERUSER attribute, so only set it on CREATE and keep the ALTER statement
-- to LOGIN/password for idempotent reruns on managed databases.
ALTER ROLE :"app_user" WITH LOGIN PASSWORD :'app_password';

GRANT CONNECT ON DATABASE :"db_name" TO :"app_user";
GRANT USAGE ON SCHEMA public TO :"app_user";
REVOKE CREATE ON SCHEMA public FROM :"app_user";

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO :"app_user";
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO :"app_user";

ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app_user";
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO :"app_user";
