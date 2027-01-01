-- Full review of 0.5.0.

-- Every rule names the schemas it reads. Without that, Postgres looks at the session's temporary tables first, and a temporary table called
-- `installation`, or even `pg_roles`, would answer in place of the real one. A test lists any function that forgets it.
DO $$
DECLARE f regprocedure;
BEGIN
  FOR f IN SELECT p.oid FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.prokind = 'f' AND p.proconfig IS NULL
             AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e') LOOP
    EXECUTE format('ALTER FUNCTION %s SET search_path = public, pg_temp', f);
  END LOOP;
END $$;
