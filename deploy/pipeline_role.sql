-- The role of the scheduled pipeline. `boe_pipeline` reads, inserts and updates rows, and cannot
-- create, alter or delete anything, nor write `migrations`: a failure of the pipeline cannot apply a
-- migration or break the append-only rule. It can still UPDATE a versioned row's values; only the code
-- prevents that.
--
-- It is server configuration, so it is not in migrations/. The owner of the database runs it once:
-- `psql -d <database> -f deploy/pipeline_role.sql`. It can run twice. It sets no password: the owner
-- does that with `\password boe_pipeline`.
--
-- ALTER DEFAULT PRIVILEGES names the owner of `migrations`, the role that applies them, so that what a
-- later migration creates reaches this role too. Whoever runs the file has to be that owner, a member
-- of it or a superuser.
--
-- The functions are granted explicitly because the indexes call `awardee_key` and `normalize_search`,
-- and the copies take them away from PUBLIC (demo_roles.sql).
--
-- The last block fails if the role still ends up with a right it must not have, for instance through
-- PUBLIC.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'boe_pipeline') THEN
        CREATE ROLE boe_pipeline LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
    END IF;
END
$$;

DO $$
BEGIN
    EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO boe_pipeline', current_database());
END
$$;
GRANT USAGE ON SCHEMA public TO boe_pipeline;

GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO boe_pipeline;
-- Applying a migration is the owner's job.
REVOKE INSERT, UPDATE ON public.migrations FROM boe_pipeline;

-- SELECT because `pg_dump` reads a sequence's state with it.
GRANT SELECT, USAGE ON ALL SEQUENCES IN SCHEMA public TO boe_pipeline;

-- The two advisory locks the pipeline takes. demo_roles.sql revokes them from PUBLIC in the copies.
GRANT EXECUTE ON FUNCTION pg_catalog.pg_try_advisory_lock(bigint),
                          pg_catalog.pg_advisory_xact_lock(bigint) TO boe_pipeline;

GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO boe_pipeline;

DO $$
DECLARE
    owner_name text;
BEGIN
    SELECT pg_get_userbyid(relowner) INTO owner_name FROM pg_class WHERE oid = 'public.migrations'::regclass;
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT, INSERT, UPDATE ON TABLES TO boe_pipeline', owner_name);
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT, USAGE ON SEQUENCES TO boe_pipeline', owner_name);
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT EXECUTE ON FUNCTIONS TO boe_pipeline', owner_name);
END
$$;

DO $$
DECLARE
    table_name text;
BEGIN
    IF has_schema_privilege('boe_pipeline', 'public', 'CREATE') THEN
        RAISE EXCEPTION 'boe_pipeline can create in public and must not';
    END IF;
    IF has_table_privilege('boe_pipeline', 'public.migrations', 'INSERT')
       OR has_table_privilege('boe_pipeline', 'public.migrations', 'UPDATE') THEN
        RAISE EXCEPTION 'boe_pipeline can write public.migrations and must not';
    END IF;
    FOR table_name IN
        SELECT c.oid::regclass::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
          AND (has_table_privilege('boe_pipeline', c.oid, 'DELETE')
               OR has_table_privilege('boe_pipeline', c.oid, 'TRUNCATE'))
    LOOP
        RAISE EXCEPTION 'boe_pipeline can delete from or truncate % and must not', table_name;
    END LOOP;
END
$$;
