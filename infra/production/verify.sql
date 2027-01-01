-- After migration, run as migration role before opening ingress.
BEGIN;
DO $$
BEGIN
  IF current_database() <> 'twerz_production'
    OR (SELECT array_agg(version_num::text) FROM alembic_version) IS DISTINCT FROM ARRAY['0033']
  THEN RAISE EXCEPTION 'Unexpected target or schema revision'; END IF;
  IF (SELECT count(*) FROM pg_roles r
      WHERE rolname IN ('twerz_schema','twerz_runtime','twerz_identity','twerz_worker','twerz_inviter','twerz_recovery')
        AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolbypassrls OR rolreplication OR rolinherit)
        AND rolcanlogin=(rolname <> 'twerz_schema')
        AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid)) <> 6
  THEN RAISE EXCEPTION 'Unsafe production privileges'; END IF;
  IF EXISTS (SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relkind IN ('r','p')
      AND (pg_get_userbyid(c.relowner) IN ('twerz_runtime','twerz_identity','twerz_worker')
      OR has_table_privilege('twerz_inviter',c.oid,'SELECT')
      OR has_table_privilege('twerz_recovery',c.oid,'SELECT')))
  THEN RAISE EXCEPTION 'Unsafe ownership or operator access'; END IF;
END $$;
GRANT EXECUTE ON FUNCTION invite_first_owner(text,text) TO twerz_inviter;
GRANT EXECUTE ON FUNCTION approve_recovery(uuid,text,uuid) TO twerz_recovery;
COMMIT;
