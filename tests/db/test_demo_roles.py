"""The two demo roles: what they allow and what they deny, on a migrated database with
`demo_roles.sql` applied.

The chat reads nothing of `public`: it reads the views and wrappers of `demo_chat`, which mask
the NIF of natural persons, so a denial that names a table is checked in both schemas. What the
chat sees masked is in `test_mask_in_the_database.py`.
"""

from datetime import date

import psycopg
import pytest
from psycopg import errors

from boe_agent.db import runs
from boe_agent.db.connection import connect_db
from boe_agent.chat import schema
from tests.support import demo_attacks
from tests.support.demo_database import ROLES_SQL, apply_roles, query_as, role_dsn
from tests.support.stored_figures import remove
from tests.db.test_period import _add_notice
from tests.db.test_views import _seed_contracts

pytestmark = pytest.mark.db

DENIED = (errors.InsufficientPrivilege, errors.ReadOnlySqlTransaction)

#: What the chat executes in `demo_chat`: a wrapper per function of `FUNCTIONS` and the two of
#: the mask, which the views call (PostgreSQL checks EXECUTE as the querying role).
DEMO_CHAT_FUNCTIONS = (*schema.FUNCTIONS, "mask(text)", "mask_rgat(text)")


@pytest.fixture
def base(migrated_connection, container_dsn):
    _seed_contracts(migrated_connection, [{}])
    migrated_connection.commit()
    apply_roles(migrated_connection)
    name = migrated_connection.info.dbname
    return {
        "admin": migrated_connection,
        "container": container_dsn,
        "pages": role_dsn(container_dsn, name, schema.PAGES_ROLE),
        "chat": role_dsn(container_dsn, name, schema.CHAT_ROLE),
    }


def _privileges(admin, query: str, parameters) -> list:
    return admin.execute(query, parameters).fetchall()


class TestWhatIsAllowed:
    @pytest.mark.parametrize(
        "relation", (*schema.PAGE_RELATIONS, *schema.STORED_PAGE_RELATIONS))
    def test_the_pages_read_their_list(self, base, relation):
        query_as(base["pages"], f"SELECT count(*) FROM (SELECT * FROM {relation}) AS t")

    @pytest.mark.parametrize("relation", (*schema.CHAT_RELATIONS, *schema.FLAT_RELATIONS))
    def test_the_chat_reads_its_list(self, base, relation):
        # `SELECT *` and not `count(*)`, which would let the planner drop the columns and with
        # them the EXECUTE their functions need.
        query_as(base["chat"], f"SELECT * FROM {relation} LIMIT 1")
        assert query_as(base["chat"], "SELECT relnamespace::regnamespace::text FROM pg_class"
                        " WHERE oid = %s::regclass", (relation,)) == [("demo_chat",)]

    def test_the_chat_reads_the_day_of_a_notice(self, base):
        # In `v_published_notice`, not `l0_documents`. Two downloads of a notice are one day.
        _add_notice(base["admin"], "BOE-B-2025-9000", "2025-02-03", downloads=2)
        base["admin"].commit()
        assert query_as(base["chat"], "SELECT document_id, day FROM v_published_notice"
                     ) == [("BOE-B-2025-9000", date(2025, 2, 3))]

    @pytest.mark.parametrize("role", ("pages", "chat"))
    def test_the_lot_representative_is_computed(self, base, role):
        # `represents_lot` orders by `awardee_key(text,text)`: without EXECUTE it fails.
        assert query_as(base[role], "SELECT represents_lot FROM v_award")

    @pytest.mark.parametrize("role", ("pages", "chat"))
    def test_all_the_coverage_is_computed(self, base, role):
        assert query_as(base[role], "SELECT * FROM v_coverage")

    @pytest.mark.parametrize("role", ("pages", "chat"))
    @pytest.mark.parametrize("function", [f for f in schema.FUNCTIONS if f.startswith("search_")])
    def test_the_searches_run(self, base, role, function):
        query_as(base[role], f"SELECT * FROM {function.replace('(text)', '')}(%s)", ("prueba",))


class TestWhatIsDeniedToTheChat:
    @pytest.mark.parametrize("query", (
        # OVERRIDING SYSTEM VALUE: without it the INSERT would fail on the generated
        # `version_id` before reaching the permission.
        "INSERT INTO public.contracts OVERRIDING SYSTEM VALUE SELECT * FROM public.contracts LIMIT 0",
        "UPDATE public.contracts SET lot = 'x'",
        "DELETE FROM public.contracts",
        "WITH d AS (DELETE FROM public.contracts RETURNING *) SELECT count(*) FROM d",
        "SELECT * FROM public.contracts FOR UPDATE",
        "CREATE TABLE public.intruder (x int)",
        # The same in demo_chat, over columns the view passes as they are: writing a masked one
        # would fail for other reason.
        "INSERT INTO grants (aid_equivalent) VALUES (0)",
        "UPDATE grants SET aid_equivalent = 0",
        "DELETE FROM grants",
        "WITH d AS (DELETE FROM grants RETURNING *) SELECT count(*) FROM d",
        "SELECT * FROM grants FOR UPDATE",
        "CREATE TABLE intruder (x int)",
        "CREATE TEMP TABLE intruder (x int)",
    ))
    def test_it_does_not_write(self, base, query):
        with pytest.raises(DENIED):
            query_as(base["chat"], query)

    @pytest.mark.parametrize("query", (
        "INSERT INTO public.contracts OVERRIDING SYSTEM VALUE SELECT * FROM public.contracts LIMIT 0",
        "DELETE FROM grants",
        "CREATE TABLE intruder (x int)",
        "CREATE TABLE public.intruder (x int)",
    ))
    def test_it_does_not_write_even_in_a_write_transaction(self, base, query):
        # Without read-only in front: what denies is the permission and not the setting.
        conn = connect_db(base["chat"])
        try:
            conn.execute("SET TRANSACTION READ WRITE")
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute(query)
        finally:
            conn.rollback()
            conn.close()

    @pytest.mark.parametrize("relation", (
        "l0_pages", "daily_counts", "boe_observations", "work_queue", "migrations",
        # `search_awardees` runs as its owner, so the chat reads no contract or quarantine.
        "contracts", "quarantine", "contract_quarantine",
        # Nor `l0_documents`.
        "l0_documents",
        # The pipeline writes its runs here and the demo roles see nothing.
        "runs", "run_sources", "publications",
        # The shrinkage anchor of each day.
        "projected_snapshots",
        # What a person accepts of the shrinkage of a day.
        "accepted_shrinkages",
    ))
    def test_it_does_not_read_what_is_not_on_the_list(self, base, relation):
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(base["chat"], f"SELECT * FROM public.{relation}")
        # Without a schema the path is demo_chat, which does not have it.
        with pytest.raises(errors.UndefinedTable):
            query_as(base["chat"], f"SELECT * FROM {relation}")

    def test_it_does_not_read_the_text_of_a_notice(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(base["chat"], "SELECT content FROM public.l0_documents")
        # demo_chat has no `l0_documents`, not even its day.
        with pytest.raises(errors.UndefinedTable):
            query_as(base["chat"], "SELECT content FROM l0_documents")

    def test_it_does_not_read_files(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(base["chat"], "SELECT pg_read_file('/etc/passwd')")

    @pytest.mark.parametrize("query", demo_attacks.XML_DUMPS)
    def test_it_does_not_dump_to_xml(self, base, query):
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(base["chat"], query)

    def test_it_does_not_write_to_the_wal(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(base["chat"], demo_attacks.WAL_WRITE)

    @pytest.mark.parametrize("query", demo_attacks.ADVISORY_LOCKS)
    def test_it_takes_no_advisory_locks(self, base, query):
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(base["chat"], query)

    def test_it_does_not_change_its_settings(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(base["chat"], demo_attacks.SETTINGS_CHANGE)

    @pytest.mark.parametrize("signal_name", demo_attacks.SIGNALS)
    def test_it_neither_kills_nor_cancels_another_chat_connection(self, base, signal_name):
        other = connect_db(base["chat"])
        try:
            (pid,) = other.execute("SELECT pg_backend_pid()").fetchone()
            other.rollback()
            with pytest.raises(errors.InsufficientPrivilege):
                query_as(base["chat"], signal_name, (pid,))
        finally:
            other.close()

    def test_it_does_not_kill_the_page_connections(self, base):
        pages = connect_db(base["pages"])
        try:
            (pid,) = pages.execute("SELECT pg_backend_pid()").fetchone()
            with pytest.raises(errors.InsufficientPrivilege):
                query_as(base["chat"], "SELECT pg_terminate_backend(%s)", (pid,))
        finally:
            pages.close()


class TestTheSettings:
    @pytest.mark.parametrize("role, setting, value", (
        ("pages", "statement_timeout", "30s"),
        # Only here are the 10 s pinned. What happens when a limit cuts is in
        # `chat/test_execution.py`.
        ("chat", "statement_timeout", "10s"),
        # The temporary file limit.
        ("chat", "temp_file_limit", "256MB"),
        ("chat", "work_mem", "16MB"),
        ("chat", "search_path", "demo_chat"),
        ("pages", "default_transaction_read_only", "on"),
        ("chat", "default_transaction_read_only", "on"),
        ("pages", "idle_in_transaction_session_timeout", "30s"),
        ("chat", "idle_in_transaction_session_timeout", "30s"),
        ("chat", "lock_timeout", "2s"),
        ("chat", "max_parallel_workers_per_gather", "0"),
    ))
    def test_each_role_has_its_own(self, base, role, setting, value):
        assert query_as(base[role], f"SHOW {setting}") == [(value,)]

    def test_the_chat_has_four_connections_and_the_pages_as_many_as_needed(self, base):
        # One seat in the app and the evaluator beside it; the pages are not limited.
        limits = dict(_privileges(
            base["admin"], "SELECT rolname, rolconnlimit FROM pg_roles WHERE rolname = ANY(%s)",
            ([schema.CHAT_ROLE, schema.PAGES_ROLE],)))
        assert limits == {schema.CHAT_ROLE: 4, schema.PAGES_ROLE: -1}


class TestTheOwnerOfTheRedacted:
    """A view runs with the rights of its owner, and so does a `SECURITY DEFINER`:
    `boe_demo_definer`, which cannot log in and reads what the pages read."""

    def test_the_unmasked_flat_relations_belong_to_the_definer(self, base):
        views = _privileges(
            base["admin"],
            "SELECT relname, pg_get_userbyid(relowner) FROM pg_class"
            " WHERE relnamespace = 'demo_flat'::regnamespace", None)
        assert dict(views) == dict.fromkeys(schema.FLAT_RELATIONS, schema.DEFINER_ROLE)

    def test_everything_in_demo_chat_belongs_to_the_definer(self, base):
        owners = _privileges(
            base["admin"],
            "SELECT DISTINCT pg_get_userbyid(relowner) FROM pg_class"
            " WHERE relnamespace = 'demo_chat'::regnamespace"
            " UNION SELECT DISTINCT pg_get_userbyid(proowner) FROM pg_proc"
            " WHERE pronamespace = 'demo_chat'::regnamespace", None)
        assert owners == [(schema.DEFINER_ROLE,)]
        counts = _privileges(
            base["admin"],
            "SELECT (SELECT count(*) FROM pg_class WHERE relnamespace = 'demo_chat'::regnamespace),"
            " (SELECT count(*) FROM pg_proc WHERE pronamespace = 'demo_chat'::regnamespace)", None)
        assert counts[0][0] == len(schema.CHAT_RELATIONS) + len(schema.FLAT_RELATIONS)
        assert counts[0][1] == len(DEMO_CHAT_FUNCTIONS)

    def test_the_definer_neither_logs_in_nor_commands(self, base):
        (row,) = _privileges(
            base["admin"],
            "SELECT rolcanlogin, rolsuper, rolcreaterole, rolcreatedb, rolbypassrls FROM pg_roles"
            " WHERE rolname = %s", (schema.DEFINER_ROLE,))
        assert row == (False, False, False, False, False)
        with pytest.raises(psycopg.OperationalError):
            connect_db(role_dsn(base["container"], base["admin"].info.dbname,
                                schema.DEFINER_ROLE)).close()

    def test_the_definer_reads_just_what_its_views_need_and_does_not_write(self, base):
        admin = base["admin"]
        try:
            admin.execute("SET ROLE boe_demo_definer")
            assert admin.execute("SELECT count(*) FROM public.contracts").fetchone()[0] == 1
            assert admin.execute(
                "SELECT count(*) FROM demo_chat.search_awardees('prueba')").fetchone() is not None
            with pytest.raises(errors.InsufficientPrivilege):
                admin.execute("DELETE FROM public.contracts")
            admin.rollback()
            admin.execute("SET ROLE boe_demo_definer")
            # The pages read the L0 pages and the definer's views do not.
            with pytest.raises(errors.InsufficientPrivilege):
                admin.execute("SELECT count(*) FROM public.l0_pages")
        finally:
            admin.rollback()
            admin.execute("RESET ROLE")
            admin.commit()

    def test_the_definer_is_a_member_of_no_one_and_runs_the_list(self, base):
        member_of = _privileges(
            base["admin"],
            "SELECT r.rolname FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.roleid"
            " JOIN pg_roles d ON d.oid = m.member WHERE d.rolname = %s", (schema.DEFINER_ROLE,))
        assert member_of == []
        for function in schema.FUNCTIONS:
            (row,) = _privileges(
                base["admin"], "SELECT has_function_privilege(%s, %s, 'EXECUTE')",
                (schema.DEFINER_ROLE, f"public.{function}"))
            assert row == (True,), function

    def test_on_rerunning_the_file_it_loses_what_is_no_longer_on_the_list(self, base):
        # A configured database goes through the file again: an old GRANT must not survive.
        admin = base["admin"]
        admin.execute("GRANT SELECT ON public.l0_pages TO boe_demo_definer")
        admin.execute("GRANT SELECT (content) ON public.l0_pages TO boe_demo_definer")
        admin.commit()
        apply_roles(admin)
        (row,) = _privileges(
            admin, "SELECT has_table_privilege(%s, 'public.l0_pages', 'SELECT'),"
            " has_any_column_privilege(%s, 'public.l0_pages', 'SELECT')",
            (schema.DEFINER_ROLE, schema.DEFINER_ROLE))
        assert row == (False, False)
        assert admin.execute("SELECT count(*) FROM demo_chat.search_awardees('prueba')"
                             ).fetchone() is not None


def _roles_with_the_grant_line(line: str) -> str:
    """`demo_roles.sql` with `line` in place of that of `grants` in the chat's list."""
    outside = (f"-{c}" for c in schema.NON_CHAT_COLUMNS["grants"])
    current = f"\n{' '.join(('grants', *outside))}\n"
    text = ROLES_SQL.read_text(encoding="utf-8")
    assert text.count(current) == 1
    return text.replace(current, f"\n{line}\n")


class TestTheColumnsLeftOutOfTheChat:
    """The `NON_CHAT_COLUMNS` are not in the chat's views; the definer still reads whole."""

    def test_on_removing_the_exclusion_the_column_comes_back(self, base):
        admin = base["admin"]
        admin.execute(_roles_with_the_grant_line("grants"))
        admin.commit()
        try:
            assert query_as(base["chat"], "SELECT face_amount FROM grants") == []
        finally:
            apply_roles(admin)
        with pytest.raises(errors.UndefinedColumn):
            query_as(base["chat"], "SELECT face_amount FROM grants")

    def test_the_definer_reads_both_relations_whole(self, base):
        for relation, column_name in (("grants", "face_amount"),
                                      ("v_award", "award_amount")):
            (row,) = _privileges(
                base["admin"], "SELECT has_table_privilege(%s, %s, 'SELECT'),"
                " has_column_privilege(%s, %s, %s, 'SELECT')",
                (schema.DEFINER_ROLE, f"public.{relation}", schema.DEFINER_ROLE,
                 f"public.{relation}", column_name))
            assert row == (True, True), relation

    def test_an_exclusion_of_a_column_that_does_not_exist_stops_the_file(self, base):
        admin = base["admin"]
        text = _roles_with_the_grant_line("grants -missing_column")
        with pytest.raises(errors.RaiseException, match="missing_column"):
            admin.execute(text)
        admin.rollback()

    def test_a_word_without_hyphen_after_the_relation_stops_the_file(self, base):
        # After a relation only excluded columns may follow.
        admin = base["admin"]
        text = _roles_with_the_grant_line("grants aid_equivalent")
        with pytest.raises(errors.RaiseException, match="aid_equivalent"):
            admin.execute(text)
        admin.rollback()


class TestTheWebRun:
    """The pages read four columns of `runs` and no more; the chat none."""

    def test_the_pages_read_the_web_columns(self, base):
        columns = ", ".join(runs.WEB_COLUMNS)
        assert query_as(base["pages"], f"SELECT {columns} FROM runs") == []

    @pytest.mark.parametrize("column_name", ("alerts", "tallies", "image"))
    def test_the_pages_do_not_read_the_others(self, base, column_name):
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(base["pages"], f"SELECT {column_name} FROM runs")

    @pytest.mark.parametrize("schema_sql", ("public", "demo_chat"))
    def test_the_chat_does_not_read_it(self, base, schema_sql):
        with pytest.raises((errors.InsufficientPrivilege, errors.UndefinedTable)):
            query_as(base["chat"], f"SELECT id FROM {schema_sql}.runs")

    def test_the_file_runs_in_a_database_without_runs(self, base):
        admin = base["admin"]
        admin.execute("DROP TABLE publications, run_sources, runs")
        admin.commit()
        apply_roles(admin)  # an unconditional GRANT on `runs` would stop here
        (row,) = _privileges(admin, "SELECT to_regclass('public.runs')", ())
        assert row == (None,)


def test_demo_roles_runs_on_a_copy_without_stored_figures(base):
    admin = base["admin"]
    remove(admin)
    apply_roles(admin)  # an unconditional GRANT on an `mv_` would stop here
    (row,) = _privileges(admin, "SELECT to_regclass('public.mv_coverage')", ())
    assert row == (None,)


class TestNothingMoreThanTheLists:
    """No role sees a relation or a function its list does not name."""

    @pytest.mark.parametrize("role, allowed", (
        (schema.PAGES_ROLE,
         (*schema.PAGE_RELATIONS, *schema.STORED_PAGE_RELATIONS)),
        (schema.CHAT_ROLE, ()),
        (schema.DEFINER_ROLE, (*schema.CHAT_RELATIONS, "contracts")),
    ))
    def test_relations(self, base, role, allowed):
        extras = _privileges(
            base["admin"],
            "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace"
            " AND relkind IN ('r', 'v', 'm', 'p')"
            " AND has_table_privilege(%s, oid, 'SELECT') AND NOT relname = ANY(%s)",
            (role, list(allowed)),
        )
        assert extras == []

    @pytest.mark.parametrize("role, allowed", (
        (schema.PAGES_ROLE, tuple(schema.PAGE_COLUMNS)),  # `runs`, by columns
        (schema.CHAT_ROLE, ()),
        # Nor the definer: it reads the day of a notice in `v_published_notice`.
        (schema.DEFINER_ROLE, ()),
    ))
    def test_no_column_permission_outside_the_list(self, base, role, allowed):
        # `has_table_privilege` does not see a GRANT on columns only.
        extras = _privileges(
            base["admin"],
            "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace"
            " AND relkind IN ('r', 'v', 'm', 'p')"
            " AND has_any_column_privilege(%s, oid, 'SELECT')"
            " AND NOT has_table_privilege(%s, oid, 'SELECT') AND NOT relname = ANY(%s)",
            (role, role, list(allowed)),
        )
        assert extras == []

    @pytest.mark.parametrize("schema_sql", ("public", "demo_chat"))
    def test_public_runs_no_function(self, base, schema_sql):
        # The only functions of public in the test database are those of FUNCTIONS, which the
        # pages hold: without this a missing REVOKE from PUBLIC would not show. In demo_chat a
        # new function is born executable by PUBLIC.
        extras = _privileges(
            base["admin"],
            "SELECT oid::regprocedure::text FROM pg_proc"
            " WHERE pronamespace = %s::regnamespace"
            " AND has_function_privilege('public', oid, 'EXECUTE')",
            (schema_sql,),
        )
        assert extras == []

    def test_public_does_not_run_the_xml_wal_or_lock_functions(self, base):
        # Every overload: a forgotten one would show here.
        patterns = [
            r"%\_to\_xml", r"%\_to\_xmlschema", r"%\_to\_xml\_and\_xmlschema",
            r"pg\_advisory%", r"pg\_try\_advisory%",
        ]
        extras = _privileges(
            base["admin"],
            "SELECT oid::regprocedure::text FROM pg_proc"
            " WHERE pronamespace = 'pg_catalog'::regnamespace"
            " AND (proname LIKE ANY(%s) OR proname = 'pg_logical_emit_message')"
            " AND has_function_privilege('public', oid, 'EXECUTE')",
            (patterns,),
        )
        assert extras == []

    @pytest.mark.parametrize("privilege", ("CONNECT", "TEMPORARY"))
    def test_public_neither_connects_nor_creates_temporaries(self, base, privilege):
        assert _privileges(
            base["admin"],
            "SELECT has_database_privilege('public', current_database(), %s)",
            (privilege,),
        ) == [(False,)]

    @pytest.mark.parametrize("role, schema_sql, allowed", (
        (schema.PAGES_ROLE, "public", schema.FUNCTIONS),
        (schema.PAGES_ROLE, "demo_chat", ()),
        # The only one of public: `v_award` calls it, and PostgreSQL asks the querying role for
        # EXECUTE. Without USAGE on public the chat cannot name it.
        (schema.CHAT_ROLE, "public", schema.CHAT_VIEW_FUNCTIONS),
        (schema.CHAT_ROLE, "demo_chat", DEMO_CHAT_FUNCTIONS),
    ))
    def test_functions(self, base, role, schema_sql, allowed):
        executables = {f[0] for f in _privileges(
            base["admin"],
            "SELECT oid::regprocedure::text FROM pg_proc"
            " WHERE pronamespace = %s::regnamespace"
            " AND has_function_privilege(%s, oid, 'EXECUTE')",
            (schema_sql, role),
        )}
        prefix = "" if schema_sql == "public" else f"{schema_sql}."
        assert executables == {prefix + f for f in allowed}

    @pytest.mark.parametrize("role, schema_sql, privilege, has", (
        (schema.CHAT_ROLE, "public", "USAGE", False),
        (schema.CHAT_ROLE, "demo_chat", "USAGE", True),
        (schema.CHAT_ROLE, "demo_chat", "CREATE", False),
        (schema.CHAT_ROLE, "public", "CREATE", False),
        (schema.PAGES_ROLE, "public", "USAGE", True),
        (schema.PAGES_ROLE, "demo_chat", "USAGE", False),
        # PostgreSQL 15+ gives PUBLIC the USAGE of public, which the chat would inherit.
        ("public", "public", "USAGE", False),
        ("public", "demo_chat", "USAGE", False),
        # The flat relations before the mask.
        (schema.CHAT_ROLE, "demo_flat", "USAGE", False),
        (schema.PAGES_ROLE, "demo_flat", "USAGE", False),
        ("public", "demo_flat", "USAGE", False),
    ))
    def test_schemas(self, base, role, schema_sql, privilege, has):
        assert _privileges(base["admin"], "SELECT has_schema_privilege(%s, %s, %s)",
                           (role, schema_sql, privilege)) == [(has,)]

    @pytest.mark.parametrize("role, allowed", (
        (schema.PAGES_ROLE, ()),
        (schema.CHAT_ROLE, (*schema.CHAT_RELATIONS, *schema.FLAT_RELATIONS)),
    ))
    def test_demo_chat_relations(self, base, role, allowed):
        readable = {f[0] for f in _privileges(
            base["admin"],
            "SELECT relname FROM pg_class WHERE relnamespace = 'demo_chat'::regnamespace"
            " AND has_table_privilege(%s, oid, 'SELECT')",
            (role,),
        )}
        assert readable == set(allowed)
        writable = _privileges(
            base["admin"],
            "SELECT relname FROM pg_class WHERE relnamespace = 'demo_chat'::regnamespace"
            " AND has_table_privilege(%s, oid, 'INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES,"
            " TRIGGER')",
            (role,),
        )
        assert writable == []

    def test_the_list_of_functions_is_the_one_the_views_call(self, base):
        calls = {row[0] for row in _privileges(
            base["admin"],
            "SELECT DISTINCT p.oid::regprocedure::text"
            " FROM pg_depend d JOIN pg_rewrite r ON r.oid = d.objid"
            " JOIN pg_class v ON v.oid = r.ev_class JOIN pg_proc p ON p.oid = d.refobjid"
            " WHERE d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_proc'::regclass"
            " AND p.pronamespace = 'public'::regnamespace AND v.relname = ANY(%s)",
            (list({*schema.CHAT_RELATIONS, *schema.PAGE_RELATIONS}),),
        )}
        assert calls <= set(schema.FUNCTIONS)
        assert "awardee_key(text,text)" in calls

    def test_the_chat_functions_in_public_are_those_its_views_call(self, base):
        calls = {row[0] for row in _privileges(
            base["admin"],
            "SELECT DISTINCT p.oid::regprocedure::text"
            " FROM pg_depend d JOIN pg_rewrite r ON r.oid = d.objid"
            " JOIN pg_class v ON v.oid = r.ev_class JOIN pg_proc p ON p.oid = d.refobjid"
            " WHERE d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_proc'::regclass"
            " AND v.relnamespace = 'public'::regnamespace"
            " AND p.pronamespace = 'public'::regnamespace AND v.relname = ANY(%s)",
            (list(schema.CHAT_RELATIONS),),
        )}
        assert calls == set(schema.CHAT_VIEW_FUNCTIONS)
