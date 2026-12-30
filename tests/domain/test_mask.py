"""Tests of `boe_agent.domain.mask`: the mask character of BDNS and its two predicates.

Besides the predicates, they compare the `LIKE '%*%'` patterns of the schema with `MASK_PATTERN` as text, and check
that the three modules that need the predicates import the same function objects and not copies."""

import re

import pytest

from boe_agent.domain import mask
from boe_agent.domain.mask import MASK_PATTERN, contains_mask, is_initial_mask
from tests.support.migration_text import (
    ROOT,
    NO_NAME,
    constraints_mentioning,
    constraint_body,
    function_body,
    view_body,
    constraint_definition,
    last_migration_with_function,
    last_migration_with_view,
)

#: An organisation whose asterisk is not at the start: a prefix filter lets it through and the schema rejects it.
ORG_WITH_ASTERISK = "J44511038 STAR * OF THE SEA ASSOCIATION"
MASKED_PERSON = "***7919** SYNTHETIC PERSON 001"


class TestPredicates:
    @pytest.mark.parametrize(
        "value,expected",
        [
            (MASKED_PERSON, True),
            ("  " + MASKED_PERSON, True),  # a leading space does not hide it
            ("* STARTS WITH AN ASTERISK", True),
            ("J44511038 AN ORGANISATION SL", False),
            (ORG_WITH_ASTERISK, False),
            ("ENDS WITH AN ASTERISK *", False),
        ],
    )
    def test_is_initial_mask(self, value, expected):
        assert is_initial_mask(value) is expected

    @pytest.mark.parametrize(
        "value,expected",
        [
            (MASKED_PERSON, True),
            (ORG_WITH_ASTERISK, True),
            ("ENDS WITH AN ASTERISK *", True),
            ("J44511038 AN ORGANISATION SL", False),
            ("", False),
        ],
    )
    def test_contains_mask(self, value, expected):
        assert contains_mask(value) is expected


#: Every CHECK that mirrors `MASK_PATTERN`: the migration that wrote it, its name there and its name since `0049`.
#: Those of `0008` guard the two name tables, where a masked name would be a person the source hid.
_MASK_CONSTRAINTS = (
    "grants_beneficiary_not_masked",
    "grants_beneficiary_nif_not_masked",
    "quarantine_detail_not_masked",
    "quarantine_partial_not_masked",
    "entities_preferred_name_not_masked",
    "entity_names_name_raw_not_masked",
)

#: The views that flag a masked row. `v_award.awardee_without_key` is the one definition of that predicate.
_MASK_VIEWS = ("v_award",)

#: The functions that look at the mask to classify: `search_awardees` to choose the shape of a row and `awardee_key`,
#: the grain of a contract, to fall back to the name when a NIF is masked.
_MASK_FUNCTIONS = ("search_awardees", "awardee_key")

#: Objects that used the pattern before `0049` dropped them and created the ones above.
_DROPPED_BY_0049 = {"buscar_adjudicatarios", "clave_adjudicatario", "v_adjudicacion"}


def _not_like_pattern(sql: str, constraint: str) -> str:
    """The literal of the first `NOT LIKE` in the body of that constraint, comments stripped."""
    match = re.search(r"NOT LIKE\s*'([^']*)'", constraint_body(sql, constraint))
    assert match, f"the constraint {constraint!r} holds no `NOT LIKE` to compare with the mask"
    return match.group(1)


class TestTheMigrationPatternDoesNotMoveWithoutTheCode:
    """The schema's copies of the pattern against `MASK_PATTERN`, as text and without Postgres.

    `tests/db/test_versioned_grants_mirror.py` checks the same against a real engine."""

    @pytest.mark.parametrize("constraint", _MASK_CONSTRAINTS)
    def test_the_check_is_still_not_like_percent_mask_percent(self, constraint):
        sql, name = constraint_definition(constraint)
        pattern = _not_like_pattern(sql, name)
        assert pattern == f"%{MASK_PATTERN}%", (
            f"{constraint} says NOT LIKE '{pattern}' but MASK_PATTERN is {MASK_PATTERN!r}"
        )

    @pytest.mark.parametrize("view_name", _MASK_VIEWS)
    def test_the_view_flags_with_the_same_pattern_as_the_constant(self, view_name):
        path = last_migration_with_view(view_name)
        body = view_body(path.read_text(encoding="utf-8"), view_name)
        match = re.search(r"(?<!NOT )\bLIKE\s*'([^']*)'", body)
        assert match is not None, f"the view {view_name!r} holds no `LIKE`"
        pattern = match.group(1)
        assert pattern == f"%{MASK_PATTERN}%", (
            f"{view_name} says LIKE '{pattern}' but MASK_PATTERN is {MASK_PATTERN!r}"
        )

    @pytest.mark.parametrize("function", _MASK_FUNCTIONS)
    def test_the_function_looks_with_the_same_pattern_as_the_constant(self, function):
        path = last_migration_with_function(function)
        body = function_body(path.read_text(encoding="utf-8"), function)
        match = re.search(r"(?:NOT\s+)?LIKE\s*'([^']*)'", body)
        assert match is not None, f"the function {function!r} holds no `LIKE`"
        pattern = match.group(1)
        assert pattern == f"%{MASK_PATTERN}%", (
            f"{function} says LIKE '{pattern}' but MASK_PATTERN is {MASK_PATTERN!r}"
        )

    def test_no_mask_check_of_the_schema_is_left_out_of_the_list(self):
        """Sweeps every migration, so that a new mask guard cannot be born outside the lists above."""
        declared = (
            {constraint_definition(c)[1] for c in _MASK_CONSTRAINTS}
            | {*_MASK_VIEWS, *_MASK_FUNCTIONS, *_DROPPED_BY_0049}
        )
        found = set()
        unnamed_in = []
        for sql in sorted((ROOT / "migrations").glob("*.sql")):
            here = constraints_mentioning(sql.read_text(encoding="utf-8"), MASK_PATTERN)
            found |= here
            if NO_NAME in here:
                unnamed_in.append(sql.name)
        advice = (
            f". {unnamed_in} hold an unnamed mask guard written inline on a column: give it a `CONSTRAINT <name>` "
            f"and add it to _MASK_CONSTRAINTS"
            if unnamed_in
            else ""
        )
        assert found == declared, (
            f"the mask guards of the schema and the lists differ: only in the schema {sorted(found - declared)}, "
            f"only in the lists {sorted(declared - found)}{advice}"
        )


class TestTheThreeImportsShare:
    """Object identity: a local copy that behaves the same today would pass any test of behaviour."""

    def test_bdns_imports_is_initial_mask(self):
        import boe_agent.sources.bdns as bdns

        assert bdns.is_initial_mask is mask.is_initial_mask

    def test_grants_imports_both_functions(self):
        import boe_agent.parsing.grants as grants

        assert grants.is_initial_mask is mask.is_initial_mask
        assert grants.contains_mask is mask.contains_mask

    def test_l1_imports_both_functions_and_the_constant(self):
        from boe_agent.db import versioned_grants

        assert versioned_grants.is_initial_mask is mask.is_initial_mask
        assert versioned_grants.contains_mask is mask.contains_mask
        assert versioned_grants.MASK_PATTERN is mask.MASK_PATTERN


class TestTheScanHasNoBlindSpot:
    """`constraints_mentioning` on SQL written here: a guard with no name, inline on a column, must still show."""

    def test_sees_a_mask_guard_written_inline_on_the_column(self):
        sql = (
            "CREATE TABLE t (\n"
            "  name text NOT NULL CHECK (name NOT LIKE '*%'),\n"
            "  CONSTRAINT t_other CHECK (name <> '')\n"
            ");"
        )
        assert constraints_mentioning(sql, MASK_PATTERN) == {NO_NAME}

    def test_a_named_guard_is_still_reported_under_its_name(self):
        sql = (
            "CREATE TABLE t (\n"
            "  name text NOT NULL,\n"
            "  CONSTRAINT t_not_masked CHECK (name NOT LIKE '%*%')\n"
            ");"
        )
        assert constraints_mentioning(sql, MASK_PATTERN) == {"t_not_masked"}

    def test_a_comment_before_the_first_constraint_does_not_count(self):
        # Migration headers quote patterns.
        sql = (
            "-- This table has CHECK (name NOT LIKE '%*%') on the name.\n"
            "CREATE TABLE t (\n"
            "  name text NOT NULL,\n"
            "  CONSTRAINT t_not_empty CHECK (name <> '')\n"
            ");"
        )
        assert constraints_mentioning(sql, MASK_PATTERN) == set()

    @pytest.mark.parametrize("create", ["CREATE VIEW", "CREATE OR REPLACE VIEW"])
    def test_a_view_body_is_reported_under_the_view_name(self, create):
        sql = (
            f"{create} v_some AS\n"
            "SELECT nif, (nif LIKE '%*%') AS without_key FROM t;"
        )
        assert constraints_mentioning(sql, MASK_PATTERN) == {"v_some"}

    @pytest.mark.parametrize("create", ["CREATE FUNCTION", "CREATE OR REPLACE FUNCTION"])
    def test_a_function_body_is_reported_under_the_function_name(self, create):
        sql = (
            f"{create} f(nif text) RETURNS boolean\n"
            "LANGUAGE sql STABLE\n"
            "AS $$\n"
            "  SELECT nif NOT LIKE '%*%'\n"
            "$$;"
        )
        assert constraints_mentioning(sql, MASK_PATTERN) == {"f"}

    def test_a_guard_AFTER_a_function_closes_is_still_unnamed(self):
        # A function ends at `$$;` and not at the first `;`, which its body may hold.
        sql = (
            "CREATE FUNCTION f(nif text) RETURNS boolean\n"
            "LANGUAGE sql STABLE\n"
            "AS $$\n"
            "  SELECT nif NOT LIKE '%*%'\n"
            "$$;\n"
            "CREATE TABLE u (\n"
            "  name text NOT NULL CHECK (name NOT LIKE '*%')\n"
            ");"
        )
        assert constraints_mentioning(sql, MASK_PATTERN) == {"f", NO_NAME}

    def test_a_function_close_apart_from_the_semicolon_has_an_end(self):
        # `$$ LANGUAGE sql STABLE;` holds no literal `$$;`.
        sql = (
            "CREATE FUNCTION f(nif text) RETURNS boolean\n"
            "AS $$\n"
            "  SELECT nif NOT LIKE '%*%'\n"
            "$$ LANGUAGE sql STABLE;\n"
            "CREATE TABLE u (\n"
            "  name text NOT NULL CHECK (name NOT LIKE '*%')\n"
            ");"
        )
        assert constraints_mentioning(sql, MASK_PATTERN) == {"f", NO_NAME}

    def test_an_inline_check_is_still_unnamed_when_there_are_views(self):
        sql = (
            "CREATE TABLE t (\n"
            "  name text NOT NULL CHECK (name NOT LIKE '*%')\n"
            ");\n"
            "CREATE VIEW v_some AS SELECT name FROM t;"
        )
        assert constraints_mentioning(sql, MASK_PATTERN) == {NO_NAME}

    def test_an_inline_check_AFTER_a_view_is_still_unnamed(self):
        # A view ends at its `;`, or the guard behind it would take its name.
        sql = (
            "CREATE VIEW v_some AS SELECT name FROM t;\n"
            "CREATE TABLE u (\n"
            "  name text NOT NULL CHECK (name NOT LIKE '%*%')\n"
            ");"
        )
        assert constraints_mentioning(sql, MASK_PATTERN) == {NO_NAME}

    def test_a_mention_before_any_marker_is_still_unnamed(self):
        sql = (
            "UPDATE t SET flagged = true WHERE name LIKE '%*%';\n"
            "CREATE VIEW v_some AS SELECT name FROM t;"
        )
        assert constraints_mentioning(sql, MASK_PATTERN) == {NO_NAME}
