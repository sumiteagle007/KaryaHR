-- KaryaHR PostgreSQL Initialization Script
-- Runs automatically on fresh Postgres container startup.
-- APP_DB_PASSWORD must be provided by the container environment.

CREATE EXTENSION IF NOT EXISTS btree_gist;

-- Dedicated schema for RLS helper functions
CREATE SCHEMA IF NOT EXISTS app;

\getenv app_db_password APP_DB_PASSWORD

-- Non-superuser, non-owner runtime role (cannot bypass FORCE ROW LEVEL SECURITY)
DO $$
BEGIN
  IF current_setting('karyahr.app_db_password_present', true) IS NULL THEN
    NULL;
  END IF;
END
$$;

SELECT set_config('karyahr.app_db_password', :'app_db_password', false);

DO $$
DECLARE
  app_pw text := current_setting('karyahr.app_db_password', true);
BEGIN
  IF app_pw IS NULL OR length(app_pw) = 0 THEN
    RAISE EXCEPTION 'APP_DB_PASSWORD is required to create the karyahr_app role';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'karyahr_app') THEN
    EXECUTE format(
      'CREATE ROLE karyahr_app WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS',
      app_pw
    );
  END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO karyahr_app;
GRANT USAGE ON SCHEMA app TO karyahr_app;

-- Default privileges for objects created by karyahr_migrator
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO karyahr_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO karyahr_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA app GRANT EXECUTE ON FUNCTIONS TO karyahr_app;
