"""The check before running the model's SQL: a courtesy, not the barrier."""

import pytest

from boe_agent.chat.guard import BANNED_FUNCTIONS, Rejection, run_check


@pytest.mark.parametrize("entry, output", (
    ("SELECT 1", "SELECT 1"),
    ("select 1;", "select 1"),
    ("  -- comment\nSELECT 1 ;  ", "SELECT 1"),
    ("/* one */ /* two */ WITH x AS (SELECT 1) SELECT * FROM x",
     "WITH x AS (SELECT 1) SELECT * FROM x"),
    ("(SELECT 1) UNION (SELECT 2)", "(SELECT 1) UNION (SELECT 2)"),
))
def test_what_passes(entry, output):
    assert run_check(entry) == output


@pytest.mark.parametrize("entry, rule", (
    ("", "the query is empty"),
    ("-- only a comment", "the query is empty"),
    ("SELECT 1; SELECT 2", "more than one statement"),
    ("SELECT ';'", "more than one statement"),          # a `;` in a literal too
    ("DELETE FROM grants", "does not start with SELECT, WITH or ("),
    ("SET statement_timeout = 0", "does not start with SELECT, WITH or ("),
    ("selectx 1", "does not start with SELECT, WITH or ("),
))
def test_what_is_rejected(entry, rule):
    with pytest.raises(Rejection) as exc:
        run_check(entry)
    assert exc.value.rule == rule


def test_a_writing_cte_passes_here_and_the_role_stops_it():
    # The role is the barrier (tests/db/test_demo_roles.py).
    assert run_check("WITH d AS (DELETE FROM contracts RETURNING *) SELECT 1")


#: Each way the model could name a function: any case, quoted, with its schema, inside a CTE or
#: a WHERE, or inside a string.
SHAPES = (
    "SELECT {n}(1)",
    "SELECT {N}(1)",
    'SELECT "{n}"(1)',
    "SELECT pg_catalog.{n}(1)",
    'SELECT PG_CATALOG."{n}"(1)',
    "SELECT 1 FROM grants WHERE {n}(1) IS NULL",
    "WITH x AS (SELECT {n}(1)) SELECT * FROM x",
    "SELECT '{n}'",
    "SELECT $a${n}$a$",
)


def test_the_29_of_the_roles_file_and_two_that_run_sql_from_a_string():
    assert len(BANNED_FUNCTIONS) == len(set(BANNED_FUNCTIONS)) == 31
    assert BANNED_FUNCTIONS[-2:] == ("ts_stat", "ts_rewrite")
    assert all(n == n.lower() for n in BANNED_FUNCTIONS)


@pytest.mark.parametrize("name", BANNED_FUNCTIONS)
@pytest.mark.parametrize("shape", SHAPES)
def test_rejects_every_banned_function_in_every_form(name, shape):
    with pytest.raises(Rejection) as exc:
        run_check(shape.format(n=name, N=name.upper()))
    assert exc.value.rule == f"names {name}, a function the demo does not allow"


@pytest.mark.parametrize("entry", (
    "SELECT U&\"\\0073et_config\"('work_mem', '1GB', true)",
    "SELECT u&'\\0073et_config'",
    "SELECT 1 FROM grants WHERE name = U&'d\\0061t\\+000061'",
    # PostgreSQL reads U& right after a dollar-quoted string.
    "SELECT $a$x$a$U&\"\\0073et_config\"",
))
def test_rejects_what_is_written_with_u_ampersand(entry):
    with pytest.raises(Rejection) as exc:
        run_check(entry)
    assert exc.value.rule == "writes a name or a string with U&, which can spell any function"


@pytest.mark.parametrize("entry", (
    "SELECT mi_set_config_x FROM t",
    "SELECT set_configuration FROM t",
    "SELECT pg_advisory_locked FROM t",
    "SELECT ts_statistic FROM t",
    "SELECT ts_rank(to_tsvector('simple', 'a'), 'a'::tsquery)",
    "SELECT name FROM grants WHERE name ILIKE '%cruz roja%'",
    "SELECT 'ESU&' AS a",
))
def test_lets_through_names_that_only_contain_a_banned_one(entry):
    assert run_check(entry) == entry
