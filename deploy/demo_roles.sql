-- The roles of the demo's copy: `boe_demo_pages` reads public for the pages, and `boe_demo_chat`
-- runs the model's SQL and reads only the schema demo_chat. That schema has one view per relation of
-- the chat's list, the flat relations its prompt shows and one wrapper per function, all with the NIFs
-- of natural persons masked like web/links.py does.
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
    -- loop below) and what the generated block names.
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
DROP SCHEMA IF EXISTS demo_flat CASCADE;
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
        -- In upper case, as the flat relations give it: BOE writes some NIFs both ways.
        SELECT demo_chat.mask(upper(g.buyer_nif)) AS buyer_nif, count(*) AS matching_spellings
        FROM public.buyer_spellings g
        WHERE to_tsvector('spanish', public.normalize_search(demo_chat.mask(g.buyer_raw)))
              @@ plainto_tsquery('spanish', public.normalize_search(text))
        GROUP BY upper(g.buyer_nif)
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
GRANT SELECT ON public.mv_coverage TO boe_demo_pages;
GRANT SELECT ON public.mv_coverage_pages TO boe_demo_pages;
GRANT SELECT ON public.mv_metric_awardee_dependency TO boe_demo_pages;
GRANT SELECT ON public.mv_metric_beneficiary_dependency TO boe_demo_pages;
GRANT SELECT ON public.mv_metric_buyer_awardee_pairs TO boe_demo_pages;
GRANT SELECT ON public.mv_metric_buyer_concentration TO boe_demo_pages;
GRANT SELECT ON public.mv_metric_buyer_concentration_top3 TO boe_demo_pages;
GRANT SELECT ON public.mv_metric_composition TO boe_demo_pages;
GRANT SELECT ON public.mv_metric_cpv TO boe_demo_pages;
GRANT SELECT ON public.mv_metric_grantor_concentration TO boe_demo_pages;
GRANT SELECT ON public.mv_metric_month_end TO boe_demo_pages;
GRANT SELECT ON public.mv_metric_overlap TO boe_demo_pages;
GRANT SELECT ON public.mv_metric_procedure TO boe_demo_pages;
GRANT SELECT ON public.mv_metric_repeated_pairs TO boe_demo_pages;
GRANT SELECT ON public.mv_metric_route TO boe_demo_pages;
GRANT SELECT ON public.mv_metric_sme TO boe_demo_pages;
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
GRANT SELECT ON public.contracts TO boe_demo_definer;
GRANT SELECT ON public.v_award TO boe_demo_definer;
GRANT SELECT ON public.mv_metric_grantor_concentration TO boe_demo_definer;
GRANT SELECT ON public.mv_metric_beneficiary_dependency TO boe_demo_definer;
GRANT SELECT ON public.mv_metric_buyer_concentration TO boe_demo_definer;
GRANT SELECT ON public.mv_metric_buyer_awardee_pairs TO boe_demo_definer;
DO $$ BEGIN IF to_regclass('public.runs') IS NOT NULL THEN GRANT SELECT (id, today, finished_at, result) ON public.runs TO boe_demo_pages; END IF; END $$;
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

-- The flat relations the prompt shows (chat/schema.py:FLAT_RELATIONS), unmasked. The chat has no USAGE
-- on this schema: it reads the masked copies the loop below makes in demo_chat. Each one has a single
-- grain and its facts in its own row, so that a question needs no join: the model gets joins wrong.
--
-- They show nothing the chat could not already read. Each join is a LEFT JOIN on a unique key: it cannot
-- repeat a row, and the planner drops it when the query does not use its columns.
--
-- The totals read the stored figures (mv_). On the full copy those of the 399,925 beneficiaries take about
-- 2 seconds, most of it the mask, and the others take milliseconds.
CREATE SCHEMA demo_flat;

-- BDNS writes some names with non-breaking spaces, which no visitor types. beneficiary_id counts the
-- beneficiaries that have no NIF too. It is a number because masking a text key on every grant took a
-- count past the chat's 10 seconds. It is the entity's, since BDNS gives a few NIFs two numbers.
CREATE VIEW demo_flat.current_grants AS
SELECT g.grant_code, g.grant_date, g.registration_date,
       g.registration_date - g.grant_date AS publication_delay_days,
       g.aid_equivalent, g.instrument_raw AS instrument,
       translate(g.level1, chr(160), ' ') AS administration_level,
       translate(g.level2, chr(160), ' ') AS administration,
       translate(g.level3, chr(160), ' ') AS granting_body,
       g.grantor_id, coalesce(e.person_id, g.person_id) AS beneficiary_id, g.beneficiary_nif,
       g.beneficiary_raw AS beneficiary,
       coalesce(e.entity_kind, 'unclassified') AS beneficiary_kind,
       g.call_id, g.call_number, g.call_title, r.route_class AS award_route, g.has_project
FROM public.v_grant_rollup g
LEFT JOIN public.entities e ON e.key = 'nif:' || g.beneficiary_nif
LEFT JOIN public.call_routes r ON r.call_id = g.call_id AND r.version = 'regex-v1';

-- grantors stores the levels in lower case; in upper case they read as in current_grants.
CREATE VIEW demo_flat.grantor_totals AS
SELECT m.grantor_id, upper(g.level1) AS administration_level, upper(g.level2) AS administration,
       upper(g.level3) AS granting_body, m.grants, m.euros AS aid_equivalent, m.beneficiaries,
       m.top1_euros AS largest_beneficiary_euros, m.top3_euros AS top3_beneficiaries_euros, m.hhi
FROM public.mv_metric_grantor_concentration m
LEFT JOIN public.grantors g ON g.id = m.grantor_id;

CREATE VIEW demo_flat.beneficiary_totals AS
SELECT e.person_id AS beneficiary_id, e.nif AS beneficiary_nif, e.preferred_name AS beneficiary,
       e.entity_kind AS beneficiary_kind, m.grants, m.euros AS aid_equivalent, m.grantors,
       m.main_grantor_euros
FROM public.mv_metric_beneficiary_dependency m
LEFT JOIN public.entities e ON e.key = m.key
ORDER BY demo_chat.mask(m.key) COLLATE "C", m.euros, m.grants,
         demo_chat.mask(e.preferred_name) COLLATE "C", e.person_id, m.grantors, m.main_grantor_euros;

-- What the chat reads as v_award. public.v_award orders the awardees of a lot by their key, so both the
-- order of its rows and the one represents_lot marks would say something about the hidden digits.
CREATE VIEW demo_flat.v_award AS
SELECT document_id, lot, awardee_raw, awardee_nif, awardee_without_key, award_amount,
       upper(buyer_nif) AS buyer_nif, buyer_raw, buyer_nuts, department_code, department_raw, policy_domain, procedure_code,
       procedure_raw, contract_type_code, contract_type_raw, lot_awardees, lot_amount,
       row_number() OVER (PARTITION BY document_id, coalesce(lot, '-')
                          ORDER BY masked_key COLLATE "C", masked_name COLLATE "C") = 1
           AS represents_lot,
       unkeyed_lot, own_amount
FROM (SELECT *, demo_chat.mask(public.awardee_key(awardee_nif, awardee_raw)) AS masked_key,
             demo_chat.mask(awardee_raw) AS masked_name
      FROM public.v_award) a
ORDER BY document_id, coalesce(lot, '-'), masked_key COLLATE "C", masked_name COLLATE "C";

-- One row per award. contract_lots keeps the row that represents each lot, so its lot_amount can be
-- added up; here the money is own_amount, which is null in a shared lot. A NIF the BOE printed masked is
-- left out, because two companies can share it. A notice without lots has '-' in both relations, so that
-- joining them by lot keeps it.
--
-- OFFSET 0 joins the day before any filter. Postgres guesses that a filter on a name keeps few rows, and
-- then looks for the day of each one in the whole list: a ministry's lots took 9 seconds.
CREATE VIEW demo_flat.contract_awards AS
SELECT a.document_id AS notice_id, coalesce(a.lot, '-') AS lot, p.day AS publication_date,
       CASE WHEN NOT a.awardee_without_key THEN upper(a.awardee_nif) END AS awardee_nif,
       a.awardee_raw AS awardee, a.awardee_without_key, a.own_amount,
       a.lot_awardees > 1 AS lot_is_shared, a.contract_type_raw AS contract_type,
       a.procedure_raw AS procedure, upper(a.buyer_nif) AS buyer_nif, a.buyer_raw AS buyer, a.buyer_nuts,
       a.department_raw AS department
FROM public.v_award a
LEFT JOIN (SELECT document_id, min(day) AS day FROM public.v_published_notice GROUP BY document_id) p
       ON p.document_id = a.document_id
ORDER BY a.document_id, coalesce(a.lot, '-'),
         demo_chat.mask(public.awardee_key(a.awardee_nif, a.awardee_raw)) COLLATE "C",
         demo_chat.mask(a.awardee_raw) COLLATE "C"
OFFSET 0;

CREATE VIEW demo_flat.contract_lots AS
SELECT a.document_id AS notice_id, coalesce(a.lot, '-') AS lot, p.day AS publication_date, a.lot_amount,
       a.lot_awardees AS awardees, a.contract_type_raw AS contract_type, a.procedure_raw AS procedure,
       upper(a.buyer_nif) AS buyer_nif, a.buyer_raw AS buyer, a.buyer_nuts, a.department_raw AS department
FROM public.v_award a
LEFT JOIN (SELECT document_id, min(day) AS day FROM public.v_published_notice GROUP BY document_id) p
       ON p.document_id = a.document_id
WHERE a.represents_lot
OFFSET 0;

-- An organisation is written many ways, so buyer_totals and awardee_totals show its most used spelling.
-- Its ties, and the rows of awardee_totals and beneficiary_totals, go by the masked text: the order of
-- the raw one would say something about the hidden digits.
--
-- The metrics keep apart a buyer whose NIF comes in two cases, so its figures are grouped again. hhi is
-- the metric's: the squared share of each awardee with a NIF in what they all won alone.
CREATE VIEW demo_flat.buyer_totals AS
SELECT m.buyer_nif, s.buyer_raw AS buyer, m.contracts, m.lot_amount, coalesce(p.awardees, 0) AS awardees,
       p.largest_awardee_euros, p.hhi
FROM (SELECT upper(buyer_nif) AS buyer_nif, sum(contracts)::bigint AS contracts,
             sum(euros) AS lot_amount
      FROM public.mv_metric_buyer_concentration GROUP BY upper(buyer_nif)) m
LEFT JOIN (SELECT buyer_nif, count(*) AS awardees, max(euros) AS largest_awardee_euros,
                  round(sum((euros / nullif(total, 0)) ^ 2) * 10000, 2) AS hhi
           FROM (SELECT upper(buyer_nif) AS buyer_nif, sum(euros) AS euros,
                        sum(sum(euros)) OVER (PARTITION BY upper(buyer_nif)) AS total
                 FROM public.mv_metric_buyer_awardee_pairs GROUP BY upper(buyer_nif), nif) a
           GROUP BY buyer_nif) p ON p.buyer_nif = m.buyer_nif
LEFT JOIN (SELECT DISTINCT ON (upper(buyer_nif)) upper(buyer_nif) AS buyer_nif, buyer_raw
           FROM public.buyer_spellings
           ORDER BY upper(buyer_nif), occurrences DESC, demo_chat.mask(buyer_raw) COLLATE "C") s
       ON s.buyer_nif = m.buyer_nif;

CREATE VIEW demo_flat.awardee_totals AS
SELECT t.awardee_nif, s.awardee_raw AS awardee, t.contracts, t.own_amount, t.buyers, t.shared_lots
FROM (SELECT upper(awardee_nif) AS awardee_nif, count(*) AS contracts,
             coalesce(sum(own_amount), 0) AS own_amount, count(DISTINCT upper(buyer_nif)) AS buyers,
             count(*) FILTER (WHERE lot_awardees > 1) AS shared_lots
      FROM public.v_award WHERE NOT awardee_without_key GROUP BY upper(awardee_nif)) t
LEFT JOIN (SELECT DISTINCT ON (upper(awardee_nif)) upper(awardee_nif) AS awardee_nif, awardee_raw
           FROM public.v_award WHERE NOT awardee_without_key
           GROUP BY upper(awardee_nif), awardee_raw
           ORDER BY upper(awardee_nif), count(*) DESC, demo_chat.mask(awardee_raw) COLLATE "C") s
       ON s.awardee_nif = t.awardee_nif
ORDER BY demo_chat.mask(t.awardee_nif) COLLATE "C", t.own_amount, t.contracts,
         demo_chat.mask(s.awardee_raw) COLLATE "C", t.buyers, t.shared_lots;

-- The chat's views: one per line of the list the generated block has just set, from public, and one per
-- view of demo_flat, which wins when both have the relation. demo_chat.<relation> has the columns of its
-- source, in the same order, with the same name and type, and every text column masked. The columns a
-- line names after a hyphen (v_award -award_amount) are left out.
--
-- The columns come from the catalogue, so a new one is covered without touching this file. The script
-- stops at a column whose type is not text, number, date, interval or boolean: an array, a jsonb or a
-- tsvector could carry a NIF the mask would not see.
--
-- A view reads public with its owner's rights, so the chat needs none there. The functions a view calls
-- are checked against whoever queries it, hence the chat's EXECUTE on awardee_key in the block.
DO $$
DECLARE
    listed text[];
    source text;
    line text;
    words text[];
    relation text;
    excluded text[];
    columns text;
    unmaskable text;
BEGIN
    listed := string_to_array(btrim(current_setting('boe_demo.chat_relations'), E'\n'), E'\n');
    FOR line IN
        SELECT unnest(listed)
        UNION ALL
        SELECT relname FROM pg_class
        WHERE relnamespace = 'demo_flat'::regnamespace
          AND NOT EXISTS (SELECT FROM unnest(listed) AS l WHERE split_part(l, ' ', 1) = relname)
    LOOP
        words := string_to_array(line, ' ');
        relation := words[1];
        source := CASE WHEN to_regclass(format('demo_flat.%I', relation)) IS NULL
                       THEN 'public' ELSE 'demo_flat' END;
        IF EXISTS (SELECT FROM unnest(words[2:]) AS p WHERE p NOT LIKE '-_%') THEN
            RAISE EXCEPTION '%.%: only excluded columns (-column) may follow the relation: %',
                source, relation, words[2:];
        END IF;
        excluded := ARRAY(SELECT substr(p, 2) FROM unnest(words[2:]) AS p);
        IF (SELECT count(*) FROM pg_attribute a
             WHERE a.attrelid = format('%I.%I', source, relation)::regclass
               AND a.attnum > 0 AND NOT a.attisdropped
               AND a.attname = ANY (excluded)) < cardinality(excluded) THEN
            RAISE EXCEPTION '%.%: does not have the columns it excludes: %',
                source, relation, excluded;
        END IF;
        SELECT string_agg(format('%I %s', a.attname, format_type(a.atttypid, a.atttypmod)), ', ')
          INTO unmaskable
          FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
         WHERE a.attrelid = format('%I.%I', source, relation)::regclass
           AND a.attnum > 0 AND NOT a.attisdropped
           AND NOT a.attname = ANY (excluded)
           AND t.typcategory NOT IN ('S', 'N', 'D', 'T', 'B');
        IF unmaskable IS NOT NULL THEN
            RAISE EXCEPTION '%.%: columns the mask cannot handle: %',
                source, relation, unmaskable;
        END IF;
        SELECT string_agg(
                   CASE WHEN t.typcategory = 'S'
                        THEN format('demo_chat.mask(%1$I)::%2$s AS %1$I',
                                    a.attname, format_type(a.atttypid, a.atttypmod))
                        ELSE quote_ident(a.attname) END,
                   ', ' ORDER BY a.attnum)
          INTO columns
          FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
         WHERE a.attrelid = format('%I.%I', source, relation)::regclass
           AND a.attnum > 0 AND NOT a.attisdropped
           AND NOT a.attname = ANY (excluded);
        IF columns IS NULL THEN
            RAISE EXCEPTION '%.%: no column is left', source, relation;
        END IF;
        EXECUTE format('CREATE VIEW demo_chat.%I AS SELECT %s FROM %I.%I',
                       relation, columns, source, relation);
        EXECUTE format('GRANT SELECT ON demo_chat.%I TO boe_demo_chat', relation);
        -- The whole relation, excluded columns included, because the search_* wrappers read public.grants as
        -- this owner. What the chat must not see, its view leaves out.
        EXECUTE format('GRANT SELECT ON %I.%I TO boe_demo_definer', source, relation);
    END LOOP;
END
$$;
RESET boe_demo.chat_relations;

-- Everything in both schemas goes to its owner, once it all exists. The wrappers run as that owner and
-- need USAGE to name demo_chat.mask, and so do the views of demo_chat that read demo_flat.
GRANT USAGE ON SCHEMA demo_chat, demo_flat TO boe_demo_definer;
DO $$
DECLARE
    o record;
BEGIN
    FOR o IN
        SELECT format('ALTER VIEW %s OWNER TO boe_demo_definer', oid::regclass) AS statement
        FROM pg_class
        WHERE relnamespace IN ('demo_chat'::regnamespace, 'demo_flat'::regnamespace)
          AND relkind = 'v'
        UNION ALL
        SELECT format('ALTER FUNCTION %s OWNER TO boe_demo_definer', oid::regprocedure)
        FROM pg_proc WHERE pronamespace = 'demo_chat'::regnamespace
    LOOP
        EXECUTE o.statement;
    END LOOP;
END
$$;
