-- The roles of the demo's copy: `boe_demo_pages` reads public for the pages, and `boe_demo_chat`
-- runs the model's SQL and reads only the schema demo_chat. That schema has one view per relation of
-- the chat's list and one wrapper per function, which mask the NIFs of natural persons like
-- web/links.py does.
--
-- This configures a throwaway copy: it is not in migrations/ and is never applied to 5433. It can run
-- twice. demo_roles.sh sets the passwords.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'boe_demo_pages') THEN
        CREATE ROLE boe_demo_pages LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'boe_demo_chat') THEN
        CREATE ROLE boe_demo_chat LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
    -- The owner of what demo_chat holds. A view runs with its owner's rights, and so does a SECURITY
    -- DEFINER function. It cannot log in, and of public it reads only what its views mask (granted in the
    -- loop below) and contracts (search_awardees reads it).
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'boe_demo_definer') THEN
        CREATE ROLE boe_demo_definer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END
$$;

-- By default PUBLIC can execute every function of public, connect to the database and create
-- temporary tables in it.
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
DO $$
BEGIN
    EXECUTE format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO boe_demo_pages, boe_demo_chat',
                   current_database());
END
$$;
-- With set_config the limits below would be mere suggestions, and with the other two the chat could
-- kill the pages' connections.
REVOKE EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION pg_catalog.pg_terminate_backend(integer, bigint) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION pg_catalog.pg_cancel_backend(integer) FROM PUBLIC;
-- Three more families that a read-only role must not run: those that dump tables or the whole
-- database to XML in memory (a SELECT database_to_xml(...) brought the copy down), the one that writes
-- to the WAL (about 1 GB from one SELECT), and the advisory locks (a session one survives ROLLBACK and
-- blocks whoever asks for the same number). By name, to catch every overload.
DO $$
DECLARE
    f record;
BEGIN
    FOR f IN
        SELECT oid::regprocedure AS signature FROM pg_proc
        WHERE pronamespace = 'pg_catalog'::regnamespace
          AND (proname LIKE '%\_to\_xml' OR proname LIKE '%\_to\_xmlschema'
               OR proname LIKE '%\_to\_xml\_and\_xmlschema'
               OR proname = 'pg_logical_emit_message'
               OR proname LIKE 'pg\_advisory%' OR proname LIKE 'pg\_try\_advisory%')
    LOOP
        EXECUTE format('REVOKE EXECUTE ON FUNCTION %s FROM PUBLIC', f.signature);
    END LOOP;
END
$$;

GRANT USAGE ON SCHEMA public TO boe_demo_pages;
-- The chat stays out of public. PostgreSQL 15+ gives PUBLIC USAGE on it, which the chat would
-- inherit. The REVOKEs also take back what an earlier version of this file granted. All it keeps in
-- public is EXECUTE on the functions its views call, and without USAGE it cannot name them.
REVOKE USAGE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM boe_demo_chat;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM boe_demo_chat;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM boe_demo_chat;
-- The owner of demo_chat starts from zero each time, so that no earlier grant survives.
REVOKE ALL ON SCHEMA public FROM boe_demo_definer;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM boe_demo_definer;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM boe_demo_definer;
GRANT USAGE ON SCHEMA public TO boe_demo_definer;
GRANT SELECT ON public.contracts TO boe_demo_definer;

ALTER ROLE boe_demo_pages SET default_transaction_read_only = on;
ALTER ROLE boe_demo_pages SET statement_timeout = '30s';
ALTER ROLE boe_demo_pages SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE boe_demo_chat SET default_transaction_read_only = on;
ALTER ROLE boe_demo_chat SET statement_timeout = '10s';
ALTER ROLE boe_demo_chat SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE boe_demo_chat SET temp_file_limit = '256MB';
ALTER ROLE boe_demo_chat SET work_mem = '16MB';
-- The app lets one question through at a time, and the evaluator may run beside it. With no parallel
-- workers, one query of the chat does not multiply its work by the number of cores.
ALTER ROLE boe_demo_chat CONNECTION LIMIT 4;
ALTER ROLE boe_demo_chat SET lock_timeout = '2s';
ALTER ROLE boe_demo_chat SET max_parallel_workers_per_gather = 0;
-- The model writes `FROM grants` and reads demo_chat.grants.
ALTER ROLE boe_demo_chat SET search_path = demo_chat;

-- Rebuilt whole, so that it holds exactly what this file says.
DROP SCHEMA IF EXISTS demo_chat CASCADE;
CREATE SCHEMA demo_chat;
GRANT USAGE ON SCHEMA demo_chat TO boe_demo_chat;

-- The mask of web/links.py (mask_persons) in SQL. Each NIF of a natural person that is a whole token
-- becomes '****' + its characters 5 to 8 in upper case + '*': 12345678Z gives ****5678*, nif:X1234567L
-- gives nif:****4567* and 12.345.678-Z gives ****5678*. Everything else stays. NULL gives NULL (Python
-- gives ''). tests/db/test_mask_in_the_database.py compares both masks. What neither covers is in the
-- comment of _WITH_SEPARATORS.
--
-- There are two passes. `mask` is one regexp_replace with the shapes of _WITH_SEPARATORS. At one
-- position only one branch can match, so PostgreSQL's longest match and Python's first are the same.
-- Groups that do not match give '' in the replacement, and there are nine, the most regexp_replace
-- accepts. A prefix stuck to the number (ES, NIF, DNI, NIE) comes back as it was in \1.
--
-- `mask_rgat` masks the K, L and M numbers, whose body admits letters. The mask turns them to upper
-- case, which regexp_replace cannot do, so it goes apart and runs only if the text has one. It runs
-- first, the other way round from Python, with the same result: the borders keep a token of one pass
-- from overlapping one of the other, and no shape accepts a `*` after a digit.
--
-- LANGUAGE sql, one expression and no STRICT let the planner inline `mask`: a call per row would cost
-- seconds on grants.
CREATE FUNCTION demo_chat.mask_rgat(text text) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
AS $$
    SELECT string_agg(t.chunk || coalesce(coalesce(m.token[1], '') || '****'
                                          || upper(substr(m.token[2], 5, 4)) || '*', ''),
                      '' ORDER BY t.n)
    FROM unnest(regexp_split_to_array(text,
             '(?<![0-9A-Za-z])(?:[Ee][Ss]|[Nn][Ii][FfEe]|[Dd][Nn][Ii])?[KLMklm](?=[0-9A-Za-z]{0,6}[0-9])[0-9A-Za-z]{7}[A-Za-z](?![0-9A-Za-z])'
         )) WITH ORDINALITY AS t (chunk, n)
    LEFT JOIN regexp_matches(text,
             '(?<![0-9A-Za-z])([Ee][Ss]|[Nn][Ii][FfEe]|[Dd][Nn][Ii])?([KLMklm](?=[0-9A-Za-z]{0,6}[0-9])[0-9A-Za-z]{7}[A-Za-z])(?![0-9A-Za-z])',
             'g') WITH ORDINALITY AS m (token, n) USING (n)
$$;

CREATE FUNCTION demo_chat.mask(text text) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE
AS $$
    SELECT CASE WHEN text !~ '[0-9]' THEN text ELSE regexp_replace(
        CASE WHEN text ~ '(?<![0-9A-Za-z])(?:[Ee][Ss]|[Nn][Ii][FfEe]|[Dd][Nn][Ii])?[KLMklm](?=[0-9A-Za-z]{0,6}[0-9])[0-9A-Za-z]{7}[A-Za-z](?![0-9A-Za-z])'
             THEN demo_chat.mask_rgat(text) ELSE text END,
        '(?<![0-9A-Za-z])([Ee][Ss]|[Nn][Ii][FfEe]|[Dd][Nn][Ii])?(?:'
            '(?:[0-9]\.?|[XYZxyz][- ]?)[0-9]\.?[0-9]\.?[0-9]\.?([0-9])\.?([0-9])\.?([0-9])\.?([0-9])[-.]?[A-Za-z]'
            '|(?:[XYZxyz][- ]?[0-9]{3}|[0-9]{4})([0-9]{4}) [TRWAGMYFPDXBNJZSQVHLCKE]'
            '|[0-9]{2}[-, ][0-9]{2}([0-9])[-, ]([0-9]{3})-?[A-Za-z]'
            '|[0-9]{4}[- ]([0-9]{4})-?[A-Za-z]'
        ')(?![0-9A-Za-z])',
        '\1****\2\3\4\5\6\7\8\9*', 'g') END
$$;

-- The search indexes again, over the masked text: the chat's searches match only that. They live in
-- public but depend on demo_chat.mask, so the DROP SCHEMA above takes them away. Each expression has to
-- equal its wrapper's character by character, or the search scans the whole table.
CREATE INDEX entity_names_masked_search_idx ON public.entity_names
    USING gin (to_tsvector('spanish', public.normalize_search(demo_chat.mask(name_raw))));
CREATE INDEX entities_masked_search_idx ON public.entities
    USING gin (to_tsvector('spanish', public.normalize_search(demo_chat.mask(preferred_name))));
CREATE INDEX grantor_spellings_masked_search_idx ON public.grantor_spellings
    USING gin (to_tsvector('spanish', public.normalize_search(demo_chat.mask(
        level1_raw || ' ' || coalesce(level2_raw, '') || ' ' || coalesce(level3_raw, '')))));
CREATE INDEX buyer_spellings_masked_search_idx ON public.buyer_spellings
    USING gin (to_tsvector('spanish', public.normalize_search(demo_chat.mask(buyer_raw))));
CREATE INDEX grants_masked_search_idx ON public.grants
    USING gin (to_tsvector('spanish', public.normalize_search(demo_chat.mask(
        call_title || ' ' || coalesce(co_official_description, '')))))
    WHERE valid_to IS NULL;
CREATE INDEX contracts_masked_search_idx ON public.contracts
    USING gin (to_tsvector('spanish', public.normalize_search(demo_chat.mask(awardee_raw))))
    WHERE valid_to IS NULL;

-- The seven wrappers of chat/schema.py:FUNCTIONS: the signature and columns of the function in
-- public, with every text column masked.
--
-- The five search_* do not call the function in public: they copy its body and match only the MASKED
-- text. A search over the raw text would confirm a NIF written inside a name to whoever guesses it, and
-- checking the match afterwards would still show in the time it takes. This way neither the rows nor
-- the cost depend on the hidden digits. The question is not masked.
--
-- ORDER BY repeats the public function's over the masked columns, with all of them behind to break
-- ties: the order of the raw key would reveal the order of the hidden digits.
CREATE FUNCTION demo_chat.search_awardees(text text)
    RETURNS TABLE(key text, nif text, name text, matching_spellings bigint,
                  awards bigint, with_dossier boolean, document_id text, lot text)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    WITH matching AS (
        SELECT c.document_id, c.lot, c.awardee_raw, c.awardee_nif,
               (c.awardee_nif IS NOT NULL
                AND c.awardee_nif NOT LIKE '%*%') AS is_complete
        FROM public.contracts c
        WHERE c.valid_to IS NULL
          AND to_tsvector('spanish', public.normalize_search(demo_chat.mask(c.awardee_raw)))
              @@ plainto_tsquery('spanish', public.normalize_search(text))
    ),
    by_spelling AS (
        SELECT upper(awardee_nif) AS uppercase_nif, awardee_raw, count(*) AS occurrences
        FROM matching
        WHERE is_complete
        GROUP BY 1, 2
    ),
    by_nif AS (
        SELECT uppercase_nif,
               count(*) AS spellings,
               sum(occurrences)::bigint AS rows,
               (array_agg(awardee_raw
                          ORDER BY occurrences DESC, awardee_raw COLLATE "C"))[1] AS preferred
        FROM by_spelling
        GROUP BY uppercase_nif
    ),
    b (key, nif, name, matching_spellings, awards, with_dossier,
       document_id, lot) AS (
        SELECT 'nif:' || uppercase_nif, uppercase_nif, preferred, spellings, rows,
               true, NULL::text, NULL::text
        FROM by_nif
        UNION ALL
        SELECT NULL::text, awardee_nif, awardee_raw, 1::bigint, 1::bigint,
               false, document_id, lot
        FROM matching
        WHERE NOT is_complete
    )
    SELECT t.* FROM (
        SELECT demo_chat.mask(b.key) AS key, demo_chat.mask(b.nif) AS nif,
               demo_chat.mask(b.name) AS name, b.matching_spellings,
               b.awards, b.with_dossier, demo_chat.mask(b.document_id) AS document_id,
               demo_chat.mask(b.lot) AS lot
        FROM b
    ) AS t
    ORDER BY t.awards DESC, t.with_dossier DESC, t.key, t.name COLLATE "C", t.nif,
             t.document_id, t.lot, t.matching_spellings
$$;

CREATE FUNCTION demo_chat.search_grantors(text text)
    RETURNS TABLE(id bigint, level1 text, level2 text, level3 text, matching_spellings bigint)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT t.* FROM (
        SELECT c.id, demo_chat.mask(c.level1) AS level1,
               demo_chat.mask(c.level2) AS level2,
               demo_chat.mask(c.level3) AS level3, count(*) AS matching_spellings
        FROM public.grantors c
        JOIN public.grantor_spellings g ON g.grantor_id = c.id
        WHERE to_tsvector('spanish', public.normalize_search(demo_chat.mask(
                g.level1_raw || ' ' || coalesce(g.level2_raw, '') || ' ' || coalesce(g.level3_raw, ''))))
              @@ plainto_tsquery('spanish', public.normalize_search(text))
        GROUP BY c.id, c.level1, c.level2, c.level3
    ) AS t
    ORDER BY t.matching_spellings DESC, t.id, t.level1, t.level2, t.level3
$$;

CREATE FUNCTION demo_chat.search_calls(text text)
    RETURNS TABLE(call_id bigint, call_title text, grants bigint)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT t.* FROM (
        SELECT c.call_id, demo_chat.mask(c.call_title) AS call_title,
               count(*) AS grants
        FROM public.grants c
        WHERE c.valid_to IS NULL
          AND to_tsvector('spanish', public.normalize_search(demo_chat.mask(
                c.call_title || ' ' || coalesce(c.co_official_description, ''))))
              @@ plainto_tsquery('spanish', public.normalize_search(text))
        GROUP BY c.call_id, c.call_title
    ) AS t
    ORDER BY t.grants DESC, t.call_id, t.call_title
$$;

CREATE FUNCTION demo_chat.search_entities(text text)
    RETURNS TABLE(key text, nif text, preferred_name text, matching_spellings bigint,
                  matching_occurrences bigint)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    WITH by_spelling AS (
        SELECT n.entity_key, count(*) AS spellings, sum(n.occurrences) AS occurrences
        FROM public.entity_names n
        WHERE to_tsvector('spanish', public.normalize_search(demo_chat.mask(n.name_raw)))
              @@ plainto_tsquery('spanish', public.normalize_search(text))
        GROUP BY n.entity_key
    ),
    by_name AS (
        SELECT p.key
        FROM public.entities p
        WHERE to_tsvector('spanish', public.normalize_search(demo_chat.mask(p.preferred_name)))
              @@ plainto_tsquery('spanish', public.normalize_search(text))
    )
    SELECT t.* FROM (
        SELECT demo_chat.mask(e.key) AS key, demo_chat.mask(e.nif) AS nif,
               demo_chat.mask(e.preferred_name) AS preferred_name,
               coalesce(g.spellings, 0) AS matching_spellings,
               coalesce(g.occurrences, 0) AS matching_occurrences
        FROM public.entities e
        LEFT JOIN by_spelling g ON g.entity_key = e.key
        WHERE e.key IN (SELECT entity_key FROM by_spelling
                          UNION ALL
                          SELECT key FROM by_name)
    ) AS t
    ORDER BY t.matching_occurrences DESC, t.key, t.nif, t.preferred_name,
             t.matching_spellings
$$;

CREATE FUNCTION demo_chat.search_buyers(text text)
    RETURNS TABLE(buyer_nif text, matching_spellings bigint)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT t.* FROM (
        SELECT demo_chat.mask(g.buyer_nif) AS buyer_nif, count(*) AS matching_spellings
        FROM public.buyer_spellings g
        WHERE to_tsvector('spanish', public.normalize_search(demo_chat.mask(g.buyer_raw)))
              @@ plainto_tsquery('spanish', public.normalize_search(text))
        GROUP BY g.buyer_nif
    ) AS t
    ORDER BY t.matching_spellings DESC, t.buyer_nif
$$;

CREATE FUNCTION demo_chat.awardee_key(nif text, name text) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT demo_chat.mask(public.awardee_key(nif, name))
$$;

CREATE FUNCTION demo_chat.normalize_search(text text) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT demo_chat.mask(public.normalize_search(text))
$$;

-- PUBLIC can execute a new function. The views call both mask functions, and PostgreSQL asks whoever
-- queries a view for EXECUTE on them.
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA demo_chat FROM PUBLIC;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA demo_chat TO boe_demo_chat;

-- start of the block that chat/schema.py generates: do not edit by hand
GRANT SELECT ON public.boe_observations TO boe_demo_pages;
GRANT SELECT ON public.buyer_spellings TO boe_demo_pages;
GRANT SELECT ON public.buyers TO boe_demo_pages;
GRANT SELECT ON public.call_routes TO boe_demo_pages;
GRANT SELECT ON public.contract_quarantine TO boe_demo_pages;
GRANT SELECT ON public.contracts TO boe_demo_pages;
GRANT SELECT ON public.entities TO boe_demo_pages;
GRANT SELECT ON public.entity_names TO boe_demo_pages;
GRANT SELECT ON public.grantor_spellings TO boe_demo_pages;
GRANT SELECT ON public.grantors TO boe_demo_pages;
GRANT SELECT ON public.grants TO boe_demo_pages;
GRANT SELECT ON public.l0_pages TO boe_demo_pages;
GRANT SELECT ON public.quarantine TO boe_demo_pages;
GRANT SELECT ON public.v_award TO boe_demo_pages;
GRANT SELECT ON public.v_call_route TO boe_demo_pages;
GRANT SELECT ON public.v_coverage TO boe_demo_pages;
GRANT SELECT ON public.v_coverage_pages TO boe_demo_pages;
GRANT SELECT ON public.v_grantor_delay TO boe_demo_pages;
GRANT SELECT ON public.v_metric_awardee_dependency TO boe_demo_pages;
GRANT SELECT ON public.v_metric_beneficiary_dependency TO boe_demo_pages;
GRANT SELECT ON public.v_metric_buyer_awardee_pairs TO boe_demo_pages;
GRANT SELECT ON public.v_metric_buyer_concentration TO boe_demo_pages;
GRANT SELECT ON public.v_metric_buyer_concentration_top3 TO boe_demo_pages;
GRANT SELECT ON public.v_metric_composition TO boe_demo_pages;
GRANT SELECT ON public.v_metric_cpv TO boe_demo_pages;
GRANT SELECT ON public.v_metric_grantor_concentration TO boe_demo_pages;
GRANT SELECT ON public.v_metric_month_end TO boe_demo_pages;
GRANT SELECT ON public.v_metric_overlap TO boe_demo_pages;
GRANT SELECT ON public.v_metric_procedure TO boe_demo_pages;
GRANT SELECT ON public.v_metric_repeated_pairs TO boe_demo_pages;
GRANT SELECT ON public.v_metric_route TO boe_demo_pages;
GRANT SELECT ON public.v_metric_sme TO boe_demo_pages;
GRANT SELECT ON public.v_notice_cpv TO boe_demo_pages;
GRANT SELECT ON public.v_publication_delay TO boe_demo_pages;
GRANT SELECT ON public.v_sme_award TO boe_demo_pages;
GRANT SELECT ON public.v_swept_windows TO boe_demo_pages;
GRANT SELECT ON public.work_queue TO boe_demo_pages;
DO $$ BEGIN IF to_regclass('public.runs') IS NOT NULL THEN GRANT SELECT (id, today, finished_at, result) ON public.runs TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_coverage') IS NOT NULL THEN GRANT SELECT ON public.mv_coverage TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_coverage_pages') IS NOT NULL THEN GRANT SELECT ON public.mv_coverage_pages TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metric_awardee_dependency') IS NOT NULL THEN GRANT SELECT ON public.mv_metric_awardee_dependency TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metric_beneficiary_dependency') IS NOT NULL THEN GRANT SELECT ON public.mv_metric_beneficiary_dependency TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metric_buyer_awardee_pairs') IS NOT NULL THEN GRANT SELECT ON public.mv_metric_buyer_awardee_pairs TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metric_buyer_concentration') IS NOT NULL THEN GRANT SELECT ON public.mv_metric_buyer_concentration TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metric_buyer_concentration_top3') IS NOT NULL THEN GRANT SELECT ON public.mv_metric_buyer_concentration_top3 TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metric_composition') IS NOT NULL THEN GRANT SELECT ON public.mv_metric_composition TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metric_cpv') IS NOT NULL THEN GRANT SELECT ON public.mv_metric_cpv TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metric_grantor_concentration') IS NOT NULL THEN GRANT SELECT ON public.mv_metric_grantor_concentration TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metric_month_end') IS NOT NULL THEN GRANT SELECT ON public.mv_metric_month_end TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metric_overlap') IS NOT NULL THEN GRANT SELECT ON public.mv_metric_overlap TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metric_procedure') IS NOT NULL THEN GRANT SELECT ON public.mv_metric_procedure TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metric_repeated_pairs') IS NOT NULL THEN GRANT SELECT ON public.mv_metric_repeated_pairs TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metric_route') IS NOT NULL THEN GRANT SELECT ON public.mv_metric_route TO boe_demo_pages; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metric_sme') IS NOT NULL THEN GRANT SELECT ON public.mv_metric_sme TO boe_demo_pages; END IF; END $$;
GRANT EXECUTE ON FUNCTION public.search_awardees(text) TO boe_demo_pages;
GRANT EXECUTE ON FUNCTION public.search_grantors(text) TO boe_demo_pages;
GRANT EXECUTE ON FUNCTION public.search_calls(text) TO boe_demo_pages;
GRANT EXECUTE ON FUNCTION public.search_entities(text) TO boe_demo_pages;
GRANT EXECUTE ON FUNCTION public.search_buyers(text) TO boe_demo_pages;
GRANT EXECUTE ON FUNCTION public.awardee_key(text,text) TO boe_demo_pages;
GRANT EXECUTE ON FUNCTION public.normalize_search(text) TO boe_demo_pages;
GRANT EXECUTE ON FUNCTION public.awardee_key(text,text) TO boe_demo_chat;
GRANT EXECUTE ON FUNCTION public.search_awardees(text) TO boe_demo_definer;
GRANT EXECUTE ON FUNCTION public.search_grantors(text) TO boe_demo_definer;
GRANT EXECUTE ON FUNCTION public.search_calls(text) TO boe_demo_definer;
GRANT EXECUTE ON FUNCTION public.search_entities(text) TO boe_demo_definer;
GRANT EXECUTE ON FUNCTION public.search_buyers(text) TO boe_demo_definer;
GRANT EXECUTE ON FUNCTION public.awardee_key(text,text) TO boe_demo_definer;
GRANT EXECUTE ON FUNCTION public.normalize_search(text) TO boe_demo_definer;
SET boe_demo.chat_relations = '
activities
beneficiary_types
buyer_spellings
buyers
call_routes
entities
entity_names
grantor_spellings
grantors
grants -content_hash -row_hash -face_amount
instruments
objectives
purposes
regions
regulations
sectors
v_award -award_amount
v_call_route
v_coverage
v_grant_rollup
v_metric_beneficiary_dependency
v_metric_buyer_concentration
v_metric_composition
v_metric_grantor_concentration
v_metric_month_end
v_metric_overlap
v_metric_procedure
v_metric_repeated_pairs
v_metric_route
v_publication_delay
v_published_notice
v_swept_windows
';
-- end of the generated block

-- The chat's views, one per line of the list the generated block has just set: demo_chat.<relation>
-- with the columns of public.<relation>, in the same order, with the same name and type, and every
-- text column masked. The columns a line names after a hyphen (v_award -award_amount) are left out.
--
-- The columns come from the catalogue, so a new one is covered without touching this file. The script
-- stops at a column whose type is not text, number, date, interval or boolean: an array, a jsonb or a
-- tsvector could carry a NIF the mask would not see.
--
-- A view reads public with its owner's rights, so the chat needs none there. The functions a view calls
-- are checked against whoever queries it, hence the chat's EXECUTE on awardee_key in the block.
DO $$
DECLARE
    line text;
    words text[];
    relation text;
    excluded text[];
    columns text;
    unmaskable text;
BEGIN
    FOR line IN
        SELECT l FROM regexp_split_to_table(
            btrim(current_setting('boe_demo.chat_relations'), E'\n'), E'\n') AS l
    LOOP
        words := string_to_array(line, ' ');
        relation := words[1];
        IF EXISTS (SELECT FROM unnest(words[2:]) AS p WHERE p NOT LIKE '-_%') THEN
            RAISE EXCEPTION 'public.%: only excluded columns (-column) may follow the relation: %',
                relation, words[2:];
        END IF;
        excluded := ARRAY(SELECT substr(p, 2) FROM unnest(words[2:]) AS p);
        IF (SELECT count(*) FROM pg_attribute a
             WHERE a.attrelid = format('public.%I', relation)::regclass
               AND a.attnum > 0 AND NOT a.attisdropped
               AND a.attname = ANY (excluded)) < cardinality(excluded) THEN
            RAISE EXCEPTION 'public.%: does not have the columns it excludes: %', relation, excluded;
        END IF;
        SELECT string_agg(format('%I %s', a.attname, format_type(a.atttypid, a.atttypmod)), ', ')
          INTO unmaskable
          FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
         WHERE a.attrelid = format('public.%I', relation)::regclass
           AND a.attnum > 0 AND NOT a.attisdropped
           AND NOT a.attname = ANY (excluded)
           AND t.typcategory NOT IN ('S', 'N', 'D', 'T', 'B');
        IF unmaskable IS NOT NULL THEN
            RAISE EXCEPTION 'public.%: columns the mask cannot handle: %', relation, unmaskable;
        END IF;
        SELECT string_agg(
                   CASE WHEN t.typcategory = 'S'
                        THEN format('demo_chat.mask(%1$I)::%2$s AS %1$I',
                                    a.attname, format_type(a.atttypid, a.atttypmod))
                        ELSE quote_ident(a.attname) END,
                   ', ' ORDER BY a.attnum)
          INTO columns
          FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
         WHERE a.attrelid = format('public.%I', relation)::regclass
           AND a.attnum > 0 AND NOT a.attisdropped
           AND NOT a.attname = ANY (excluded);
        IF columns IS NULL THEN
            RAISE EXCEPTION 'public.%: no column is left', relation;
        END IF;
        EXECUTE format('CREATE VIEW demo_chat.%I AS SELECT %s FROM public.%I',
                       relation, columns, relation);
        EXECUTE format('GRANT SELECT ON demo_chat.%I TO boe_demo_chat', relation);
        -- The whole relation, excluded columns included, because the search_* wrappers read public.grants as
        -- this owner. What the chat must not see, its view leaves out.
        EXECUTE format('GRANT SELECT ON public.%I TO boe_demo_definer', relation);
    END LOOP;
END
$$;
RESET boe_demo.chat_relations;

-- Everything in demo_chat goes to its owner, once it all exists. The wrappers run as that owner and
-- need USAGE to name demo_chat.mask.
GRANT USAGE ON SCHEMA demo_chat TO boe_demo_definer;
DO $$
DECLARE
    o record;
BEGIN
    FOR o IN
        SELECT format('ALTER VIEW demo_chat.%I OWNER TO boe_demo_definer', relname) AS statement
        FROM pg_class WHERE relnamespace = 'demo_chat'::regnamespace AND relkind = 'v'
        UNION ALL
        SELECT format('ALTER FUNCTION %s OWNER TO boe_demo_definer', oid::regprocedure)
        FROM pg_proc WHERE pronamespace = 'demo_chat'::regnamespace
    LOOP
        EXECUTE o.statement;
    END LOOP;
END
$$;
