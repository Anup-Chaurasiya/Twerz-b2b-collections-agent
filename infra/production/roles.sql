-- One-time setup on an EMPTY dedicated project, run by the database owner.
-- Set passwords separately with psql \password from a private terminal.
BEGIN;
DO $$
BEGIN
  IF current_database() <> 'twerz_production'
    OR EXISTS (SELECT FROM pg_tables WHERE schemaname='public')
  THEN RAISE EXCEPTION 'Expected a fresh twerz_production database'; END IF;
END $$;
CREATE ROLE twerz_schema NOLOGIN NOINHERIT;
CREATE ROLE twerz LOGIN INHERIT;
GRANT twerz_schema TO twerz;
CREATE ROLE twerz_runtime LOGIN NOINHERIT;
CREATE ROLE twerz_identity LOGIN NOINHERIT;
CREATE ROLE twerz_worker LOGIN NOINHERIT;
CREATE ROLE twerz_inviter LOGIN NOINHERIT;
CREATE ROLE twerz_recovery LOGIN NOINHERIT;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CREATE, USAGE ON SCHEMA public TO twerz, twerz_schema;
GRANT USAGE ON SCHEMA public TO twerz_runtime,twerz_identity,twerz_worker,twerz_inviter,twerz_recovery;
GRANT CONNECT ON DATABASE twerz_production TO twerz,twerz_runtime,twerz_identity,twerz_worker,twerz_inviter,twerz_recovery;
COMMIT;
