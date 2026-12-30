"""Rules on the current schema, read from the catalog of a migrated database.

All migrations are applied and what PostgreSQL keeps is read: `pg_get_viewdef`,
`pg_get_functiondef`, `pg_proc` and `pg_indexes`. Parsing `migrations/` with regular expressions
left a hole for every SQL form not foreseen. The expressions here match PostgreSQL's canonical
form: qualified names, `LIKE` written `~~`, `'spanish'::regconfig`. Function bodies keep their
comments, which are removed first.

Only rules that no behaviour test would see are here, mostly found by mutating the definition.
One database per module, since the rules only read the catalog; each test reports every offender.
"""

from __future__ import annotations

import re
import uuid
from typing import NamedTuple
from urllib.parse import urlsplit, urlunsplit

import pytest
from psycopg import sql

from boe_agent.db.connection import connect_db
from boe_agent.db.migrations import DEFAULT_DIRECTORY, apply
from tests.support.migration_text import without_comments
from tests.support.coverage_predicates import FORBIDDEN

pytestmark = pytest.mark.db

#: A new metric raises this on purpose.
METRIC_COUNT = 14


class Function(NamedTuple):
    """A `pg_proc` definition. `volatility` is `provolatile`: `i`, `s` or `v`."""

    definition: str
    volatility: str
    strict: bool
    language: str


class Catalog(NamedTuple):
    #: name -> `pg_get_viewdef(oid, true)`, views and materialized views.
    views: dict[str, str]
    #: name -> each overload, with `pg_get_functiondef` without comments.
    functions: dict[str, list[Function]]
    #: name -> `indexdef`.
    indexes: dict[str, str]

    def view_name(self, name: str) -> str:
        assert name in self.views, f"view {name!r} does not exist after applying migrations/"
        return self.views[name]

    def function(self, name: str) -> list[Function]:
        assert self.functions.get(name), f"function {name!r} does not exist after applying migrations/"
        return self.functions[name]

    def index_named(self, name: str) -> str:
        assert name in self.indexes, f"index {name!r} does not exist after applying migrations/"
        return self.indexes[name]

    def metrics(self) -> list[str]:
        return sorted(v for v in self.views if v.startswith("v_metric_"))


@pytest.fixture(scope="module")
def catalog(container_dsn) -> Catalog:
    """A new database with all of `migrations/` applied, read once."""
    db_name = f"test_{uuid.uuid4().hex}"
    admin = connect_db(container_dsn)
    admin.autocommit = True
    try:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
    finally:
        admin.close()
    try:
        conn = connect_db(urlunsplit(urlsplit(container_dsn)._replace(path=f"/{db_name}")))
        try:
            apply(conn, DEFAULT_DIRECTORY)
            views: dict[str, str] = dict(
                conn.execute(
                    "SELECT c.relname, pg_get_viewdef(c.oid, true) FROM pg_class c"
                    " JOIN pg_namespace n ON n.oid = c.relnamespace"
                    " WHERE c.relkind IN ('v', 'm') AND n.nspname = current_schema()"
                ).fetchall()
            )
            functions: dict[str, list[Function]] = {}
            for name, definition, volatility, strict, language in conn.execute(
                "SELECT p.proname, pg_get_functiondef(p.oid), p.provolatile, p.proisstrict, l.lanname"
                " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
                " JOIN pg_language l ON l.oid = p.prolang"
                " WHERE n.nspname = current_schema() AND p.prokind = 'f'"
            ).fetchall():
                functions.setdefault(name, []).append(
                    Function(without_comments(definition), volatility, strict, language)
                )
            indexes: dict[str, str] = dict(
                conn.execute(
                    "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = current_schema()"
                ).fetchall()
            )
        finally:
            conn.close()
    finally:
        admin = connect_db(container_dsn)
        admin.autocommit = True
        try:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(db_name)))
        finally:
            admin.close()
    return Catalog(views, functions, indexes)


def _outside_literals(definition: str) -> list[tuple[int, int]]:
    """`(position, parenthesis depth)` of each character outside a `'...'` literal; `''` opens and
    closes at once."""
    output, depth, in_literal = [], 0, False
    for pos, character in enumerate(definition):
        if character == "'":
            in_literal = not in_literal
            continue
        if in_literal:
            continue
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        output.append((pos, depth))
    return output


def _branches(definition: str) -> list[str]:
    """The branches of the top level `UNION ALL`; those in a subquery or a literal do not split."""
    level_zero = {pos for pos, depth in _outside_literals(definition) if depth == 0}
    cuts = [
        m for m in re.finditer(r"\bUNION\s+ALL\b", definition, flags=re.IGNORECASE) if m.start() in level_zero
    ]
    starts = [0, *(m.end() for m in cuts)]
    ends = [*(m.start() for m in cuts), len(definition)]
    return [definition[i:f] for i, f in zip(starts, ends)]


def _filter_clauses(definition: str) -> list[str]:
    """The inside of each `FILTER (WHERE ...)`, up to its own closing parenthesis."""
    depth_at = dict(_outside_literals(definition))
    clauses = []
    for marker in re.finditer(r"\bFILTER\s*\(\s*WHERE\b", definition, flags=re.IGNORECASE):
        opening = definition.index("(", marker.start())
        inside = depth_at[opening]
        closure = next(
            (p for p in range(opening + 1, len(definition)) if depth_at.get(p) == inside - 1),
            len(definition),
        )
        clauses.append(definition[marker.end() : closure])
    return clauses


def _offenders(listing: list[str], what: str) -> str:
    return f"{what}:\n  " + "\n  ".join(listing)


class TestNoMetricDefinesCoverage:
    """The share of what is missing has one definition, `v_coverage`, and no metric carries a copy.

    `v_call_route` is not a metric but feeds `v_metric_route` and has the same guards, which no
    behaviour test sees (measured)."""

    def _views(self, catalog: Catalog) -> list[str]:
        return [*catalog.metrics(), "v_call_route"]

    def test_the_count_of_metrics(self, catalog):
        assert len(catalog.metrics()) == METRIC_COUNT, catalog.metrics()

    def test_no_coverage_predicate(self, catalog):
        offenders = []
        for view_name in self._views(catalog):
            definition = catalog.view_name(view_name)
            for name, pattern in FORBIDDEN.items():
                found = re.search(pattern, definition, flags=re.IGNORECASE)
                if found:
                    offenders.append(f"{view_name}: {name} ({found.group(0)!r})")
        assert not offenders, _offenders(
            offenders, "figures that belong to `v_coverage`, inside a metric"
        )

    def test_no_filter_over_a_null(self, catalog):
        offenders = [
            f"{view_name}: FILTER (WHERE{clause})"
            for view_name in self._views(catalog)
            for clause in _filter_clauses(catalog.view_name(view_name))
            if re.search(r"\bIS\s+NULL\b", clause, flags=re.IGNORECASE)
        ]
        assert not offenders, _offenders(
            offenders, "`FILTER (WHERE ... IS NULL)` is a share of what is missing"
        )

    def test_every_branch_starts_with_its_ledger(self, catalog):
        offenders = [
            f"{view_name}: branch {i} does not start with its ledger: {' '.join(branch.split())[:80]}…"
            for view_name in catalog.metrics()
            for i, branch in enumerate(_branches(catalog.view_name(view_name)), start=1)
            if not re.match(
                r"\s*SELECT\s+'(grants|contracts)'::text\s+AS\s+ledger\s*,", branch, flags=re.IGNORECASE
            )
        ]
        assert not offenders, _offenders(offenders, "metrics without `ledger` first")


class TestTheAwardeeNifIsUppercase:
    """A metric reads the awardee's NIF as `upper(awardee_nif)`, the identity of the dossier and of
    `search_awardees`; a bare one splits `b12345678` from `B12345678`."""

    def test_no_awardee_nif_without_upper(self, catalog):
        offenders = []
        for view_name in catalog.metrics():
            definition = catalog.view_name(view_name)
            bare = [
                m.group(0)
                for m in re.finditer(r"(?:\b\w+\.)?\bawardee_nif\b", definition)
                if not re.search(r"\bupper\(\s*$", definition[: m.start()], flags=re.IGNORECASE)
            ]
            if bare:
                offenders.append(f"{view_name}: {len(bare)} without upper() ({bare[0]})")
        assert not offenders, _offenders(offenders, "`awardee_nif` without `upper()`")


class TestTheTieBreakByCodePoint:
    """The test container's default collation already sorts by byte, so no behaviour test can see a
    missing `COLLATE "C"`; the live definition is checked instead."""

    def _search_awardees(self, catalog: Catalog) -> list[str]:
        return [" ".join(f.definition.split()) for f in catalog.function("search_awardees")]

    def test_the_preferred_spelling_breaks_ties_with_collate_c(self, catalog):
        for definition in self._search_awardees(catalog):
            assert re.search(r'\bawardee_raw COLLATE "C"', definition), definition[:200]

    def test_the_final_order_breaks_ties_on_name_with_collate_c(self, catalog):
        for definition in self._search_awardees(catalog):
            assert re.search(r'\bname COLLATE "C"', definition), definition[:200]

    def test_the_buyer_top3_breaks_ties_on_nif_with_collate_c(self, catalog):
        definition = " ".join(catalog.view_name("v_metric_buyer_concentration_top3").split())
        assert re.search(
            r'ORDER BY (?:\w+\.)?euros DESC, \(?(?:\w+\.)?nif COLLATE "C"\)?\)', definition
        ), "the buyer's top 3 does not break NIF ties in `COLLATE \"C\"`"

    def test_the_main_buyer_breaks_ties_with_collate_c(self, catalog):
        definition = " ".join(catalog.view_name("v_metric_awardee_dependency").split())
        assert re.search(
            r'array_agg\((?:\w+\.)?buyer_nif ORDER BY (?:\w+\.)?euros DESC,'
            r' \(?(?:\w+\.)?buyer_nif COLLATE "C"\)?\)',
            definition,
        ), "the main buyer does not break ties in `COLLATE \"C\"`"

    def test_the_lot_representative_is_the_lowest_key_in_c(self, catalog):
        definition = " ".join(catalog.view_name("v_award").split())
        assert re.search(
            r"row_number\(\) OVER \(\w+ ORDER BY \(?awardee_key\([^)]*\) COLLATE \"C\"\)?\)"
            r" = 1 AS represents_lot\b",
            definition,
        ), "`represents_lot` is not the lowest key in `COLLATE \"C\"`"

    def test_the_cpv_label_breaks_ties_with_collate_c(self, catalog):
        # With two labels for a code in one notice, `DISTINCT ON` keeps the lowest by byte.
        definition = " ".join(catalog.view_name("v_notice_cpv").split())
        assert re.search(
            r'ORDER BY (?:\w+\.)?document_id, (?:\w+\.)?cpv_code,'
            r' \(?"?substring"?\(.*\) COLLATE "C"\)?;?$',
            definition,
        ), "the CPV label does not break ties in `COLLATE \"C\"`"


class TestTheMaskIsWrittenOnce:
    """`v_award` is the only definition of the mask predicate (`tests/domain/test_mask.py` ties its
    pattern to `MASK_PATTERN`); other columns read `awardee_without_key`. Two copies behave alike
    until they diverge. `pg_get_viewdef` writes `LIKE` as `~~`."""

    def test_a_single_like_in_v_award(self, catalog):
        definition = catalog.view_name("v_award")
        likes = re.findall(r"!?~~\*?|\b(?:NOT\s+)?I?LIKE\b", definition, flags=re.IGNORECASE)
        assert len(likes) == 1, (
            f"`v_award` writes {len(likes)} `LIKE` ({likes}): the mask predicate goes once, "
            f"in `awardee_without_key`"
        )


class TestTheRowsPerCurrentContract:
    """Money and lots in `v_coverage` count once per lot, but three rows count current rows: each
    awardee of a framework lot is its own contract. No behaviour test sees the third one."""

    FIGURES = ("awardee without a key", "buyer missing from buyers", "contract without a buyer")

    def test_they_count_rows_and_not_lots(self, catalog):
        rows = {
            m.group(1): branch
            for branch in _branches(catalog.view_name("v_coverage"))
            for m in [re.match(r"\s*SELECT\s+'contracts'::text\s+AS\s+ledger,\s*'([^']*)'::text", branch)]
            if m
        }
        offenders = []
        for figure in self.FIGURES:
            if figure not in rows:
                offenders.append(f"{figure}: missing")
            elif "'current contracts'" not in rows[figure] or "represents_lot" in rows[figure]:
                offenders.append(f"{figure}: no longer counts current rows")
        assert not offenders, _offenders(offenders, "v_coverage")


class TestTheSharedLotIsNotReadByANull:
    """A shared lot is written `lot_awardees > 1`, never `own_amount IS NULL`. Both give the same
    today only because the amount column is `NOT NULL`, so no behaviour test can tell them apart."""

    def test_no_view_asks_whether_own_amount_is_null(self, catalog):
        offenders = [
            view_name
            for view_name, definition in sorted(catalog.views.items())
            if re.search(r"\bown_amount\s+IS\s+(?:NOT\s+)?NULL\b", definition, flags=re.IGNORECASE)
        ]
        assert not offenders, _offenders(
            offenders,
            "views reading a shared lot through `own_amount IS NULL`: write `lot_awardees > 1`",
        )


class TestTheAwardeeSearchDoesNotLookAtMoney:
    """`search_awardees` finds and orders by how often a name appears, never by amount, and drops no
    award for its figure. A filter `award_amount > 0` would silently drop the 0.00 euro awards and
    left the suite green (measured). `test_awardees.py` sees an amount column in the result."""

    def test_its_body_names_no_amount(self, catalog):
        for f in catalog.function("search_awardees"):
            found = re.search(r"\b\w*amount\w*", f.definition, flags=re.IGNORECASE)
            assert found is None, found.group(0)


class TestTheRollupJoinsByTheSpellingKey:
    """`v_grant_rollup` finds each grant's grantor with one equality on
    `grantor_spellings.spelling_key`, the unique index. Three `IS NOT DISTINCT FROM` give the same
    rows but lose the index; `test_views_schema.py` checks the encoding matches the column."""

    def test_the_join_is_an_equality_against_spelling_key(self, catalog):
        definition = catalog.view_name("v_grant_rollup")
        assert re.search(
            r"\bJOIN grantor_spellings (\w+) ON [^\n]*= \1\.spelling_key\b", definition
        ), definition


class TestTheSearch:
    """The normalizer goes on both sides, in every index and in every `search_*` function.

    Behaviour tests see the normalizer and some indexes by `EXPLAIN`, not the rest. Attributes are
    read from `pg_proc`, not the text, so a later `ALTER FUNCTION` is seen."""

    INDEXES = (
        "entity_names_search_idx",
        "entities_search_idx",
        "grantor_spellings_search_idx",
        "buyer_spellings_search_idx",
        "grants_search_idx",
        "contracts_search_idx",
    )
    #: On versioned tables: only current rows are indexed.
    PARTIALS = ("grants_search_idx", "contracts_search_idx")
    FUNCTIONS = (
        "search_entities",
        "search_grantors",
        "search_buyers",
        "search_calls",
        "search_awardees",
    )

    #: What `translate` does after `upper()`: every accented vowel, in both cases, to its plain one,
    #: keeping the enye. The test container's `upper` hides a missing lowercase entry.
    ACCENTS = dict(zip("ÁÉÍÓÚÜáéíóúüñ", "AEIOUUAEIOUUÑ"))

    def test_the_normalizer_removes_every_accent_in_both_cases_and_leaves_the_enye(self, catalog):
        for f in catalog.function("normalize_search"):
            pairs = re.findall(r"'([^']*)'\s*,\s*'([^']*)'\s*\)", f.definition)
            assert pairs, f.definition
            source, target = pairs[-1]  # the last two arguments are those of `translate`
            assert len(source) == len(target), (source, target)
            translates = dict(zip(source, target))
            assert {c: translates.get(c) for c in self.ACCENTS} == self.ACCENTS, (source, target)
            assert "Ñ" not in translates, (source, target)

    def test_the_normalizer_is_immutable_and_strict(self, catalog):
        # Immutable because it sits inside six index expressions.
        for f in catalog.function("normalize_search"):
            assert (f.volatility, f.strict, f.language) == ("i", True, "sql"), f

    def test_every_index_normalizes(self, catalog):
        offenders = [i for i in self.INDEXES if "normalize_search(" not in catalog.index_named(i)]
        assert not offenders, _offenders(
            offenders, "search indexes without normalize_search: no query matches them"
        )

    def test_every_index_is_gin_over_spanish(self, catalog):
        offenders = [
            i
            for i in self.INDEXES
            if not re.search(r"\bUSING gin \(to_tsvector\('spanish'::regconfig,", catalog.index_named(i))
        ]
        assert not offenders, _offenders(offenders, "search indexes that are not gin over 'spanish'")

    def test_those_on_versioned_tables_are_partial(self, catalog):
        offenders = [
            i for i in self.PARTIALS if not re.search(r"\bWHERE \(valid_to IS NULL\)$", catalog.index_named(i))
        ]
        assert not offenders, _offenders(offenders, "indexes that index closed versions")

    def test_every_call_of_every_function_normalizes(self, catalog):
        """Each `to_tsvector` and `*to_tsquery`, not one per function: `search_entities` has two
        branches. `::regconfig` and `public.` are accepted."""
        offenders = []
        for function in self.FUNCTIONS:
            for f in catalog.function(function):
                body = f.definition
                calls = list(
                    re.finditer(
                        r"\b(to_tsvector|(?:plain|phrase|websearch_)?to_tsquery)\s*\(", body, flags=re.IGNORECASE
                    )
                )
                names = {m.group(1).lower() for m in calls}
                if "to_tsvector" not in names:
                    offenders.append(f"{function}: no to_tsvector over the column")
                if not names - {"to_tsvector"}:
                    offenders.append(f"{function}: no to_tsquery for the query")
                offenders += [
                    f"{function}: {' '.join(body[m.start() : m.end() + 40].split())}…"
                    for m in calls
                    if not re.match(
                        r"\s*'spanish'(?:::\w+)?\s*,\s*(?:public\.)?normalize_search\s*\(",
                        body[m.end() :],
                        flags=re.IGNORECASE,
                    )
                ]
        assert not offenders, _offenders(offenders, "calls that skip normalize_search")

    def test_every_function_is_stable_and_sql(self, catalog):
        # SQL and `STABLE`, so the planner inlines it and its branches reach their indexes.
        offenders = [
            f"{function}: provolatile={f.volatility!r}, language={f.language!r}"
            for function in self.FUNCTIONS
            for f in catalog.function(function)
            if (f.volatility, f.language) != ("s", "sql")
        ]
        assert not offenders, _offenders(offenders, "search functions the planner cannot inline")


class TestThePeriodIsReadOnce:
    """Each view reads `v_period` through a scalar subquery, resolved once per read, never as a `FROM`
    item. Joined, the planner spreads `current_setting` over every row, picks a Nested Loop and
    takes 11 s on a demo copy, over the chat role's `statement_timeout` (measured). Both forms give
    the same rows (`tests/db/test_fast_period.py`), so no behaviour test would see it return.

    The check walks back from each subquery's parenthesis to the first clause word at its level."""

    SCALAR = re.compile(r"\(\s*SELECT\s[^()]*?\bFROM\s+v_period\s*\)", flags=re.IGNORECASE)
    RELATION = re.compile(r"\bv_period\b(?!\.)")
    #: The words that open a clause; `FROM` and `JOIN` put what follows in the FROM.
    CLAUSES = frozenset({"SELECT", "FROM", "JOIN", "WHERE", "ON", "USING", "GROUP", "HAVING",
                         "ORDER", "LIMIT", "OFFSET", "WINDOW", "UNION", "INTERSECT", "EXCEPT",
                         "VALUES", "RETURNING", "WITH", "LATERAL"})

    @classmethod
    def _in_the_from(cls, definition: str, opens: int) -> bool:
        """Whether the parenthesis at `definition[opens]` opens a FROM item."""
        i, level = opens - 1, 0
        while i >= 0:
            c = definition[i]
            if c == ")":
                level += 1
            elif c == "(":
                if level:
                    level -= 1
                else:
                    # A parenthesis enclosing us: after a name it is a function call (an
                    # expression), else it groups and the walk goes on outwards.
                    prior = re.search(r"(\w+)\s*$", definition[:i])
                    if prior and prior.group(1).upper() not in cls.CLAUSES:
                        return False
            elif level == 0 and (c.isalnum() or c == "_"):
                start = i
                while start > 0 and (definition[start - 1].isalnum() or definition[start - 1] == "_"):
                    start -= 1
                word = definition[start:i + 1].upper()
                if word in cls.CLAUSES:
                    return word in ("FROM", "JOIN", "LATERAL")
                i = start
            i -= 1
        return False

    @classmethod
    def _unions(cls, definition: str) -> list[int]:
        """Where `definition` reads `v_period` as a FROM item: the bare relation, or a
        subquery over it placed in the FROM."""
        # Literals are blanked, keeping positions: published English text holds clause words.
        definition = re.sub(r"'[^']*'", lambda m: "'" + " " * (len(m[0]) - 2) + "'", definition)
        scalars = {}
        for m in cls.SCALAR.finditer(definition):
            # The last `v_period` of the subquery is the relation; earlier ones qualify columns.
            scalars[m.start() + m.group(0).rindex("v_period")] = m.start()
        return [
            m.start() for m in cls.RELATION.finditer(definition)
            if m.start() not in scalars or cls._in_the_from(definition, scalars[m.start()])
        ]

    def _readers(self, catalog: Catalog) -> dict[str, str]:
        return {
            view_name: definition
            for view_name, definition in sorted(catalog.views.items())
            if view_name != "v_period" and self.RELATION.search(definition)
        }

    def test_every_metric_and_coverage_read_the_period(self, catalog):
        # Without this, the rule below would pass in a database where nobody reads `v_period`.
        assert set(self._readers(catalog)) >= {
            *catalog.metrics(), "v_coverage", "v_coverage_pages"}

    @pytest.mark.parametrize("definition", (
        # A subquery in the FROM is flattened into the slow form, even written with SELECT.
        "SELECT x FROM grants CROSS JOIN ( SELECT v_period.since, v_period.until"
        " FROM v_period) q WHERE x >= q.since",
        "SELECT x FROM grants c, ( SELECT v_period.since FROM v_period) q",
        "SELECT x FROM (grants c CROSS JOIN ( SELECT v_period.since FROM v_period) q)",
        "SELECT x FROM grants c JOIN ( SELECT v_period.since FROM v_period)"
        " unnamed_subquery ON true",
        "SELECT x FROM ( SELECT v_period.since FROM v_period) q",
        "SELECT x FROM (( SELECT v_period.since FROM v_period) q CROSS JOIN grants c)",
        "SELECT x FROM grants CROSS JOIN v_period p",
        "SELECT x FROM grants, v_period",
    ))
    def test_the_rule_sees_a_union(self, definition):
        assert self._unions(definition)

    @pytest.mark.parametrize("definition", (
        "SELECT x FROM grants WHERE f >= COALESCE(( SELECT v_period.since FROM v_period),"
        " '-infinity'::date)",
        "SELECT ( SELECT v_period.since FROM v_period) AS since, x FROM grants",
        "SELECT x, ( SELECT v_period.until FROM v_period) AS until FROM grants",
        "SELECT x FROM grants WHERE (( SELECT v_period.since IS NULL AND v_period.until"
        " IS NULL FROM v_period) OR document_id IN ( SELECT f.document_id FROM"
        " v_published_notice f WHERE f.day >= COALESCE(( SELECT v_period.since FROM"
        " v_period), '-infinity'::date)))",
        "SELECT x FROM a JOIN b ON b.f >= ( SELECT v_period.since FROM v_period)",
        # A function argument in the FROM is still an expression: an InitPlan.
        "SELECT x FROM generate_series(( SELECT v_period.since FROM v_period), now(),"
        " '1 day') g",
    ))
    def test_the_rule_leaves_a_scalar_subquery(self, definition):
        assert self._unions(definition) == []

    def test_no_view_joins_v_period(self, catalog):
        offenders = []
        for view_name, definition in self._readers(catalog).items():
            loose = self._unions(definition)
            if loose:
                chunk = " ".join(definition[max(0, loose[0] - 40) : loose[0] + 30].split())
                offenders.append(f"{view_name}: {len(loose)} in the FROM, not in a scalar subquery (…{chunk}…)")
        assert not offenders, _offenders(
            offenders, "views joining `v_period` instead of `(SELECT ... FROM v_period)`"
        )
