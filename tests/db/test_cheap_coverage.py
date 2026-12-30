"""What `v_coverage` reads, and what a filter on it does not pay for.

The `WITH ... MATERIALIZED` reads only run if a branch that uses them does, so a filter by
`ledger` or `figure` skips the other shared reads. The figures are pinned by hand in
`test_coverage_period.py`.
"""

from __future__ import annotations

import pytest

from tests.db.test_coverage_period import seeded  # noqa: F401 -- a fixture

pytestmark = pytest.mark.db


def test_the_withdrawn_index_follows_its_distinct_on(migrated_connection):
    (definition,) = migrated_connection.execute(
        "SELECT pg_get_indexdef('grants_by_code_idx'::regclass)").fetchone()
    assert definition.endswith(
        "ON public.grants USING btree (grant_code, valid_from DESC, version_id DESC)"
        " INCLUDE (valid_to, aid_equivalent, grant_date)"), definition


def _reads_grants(conn, query: str) -> bool:
    """Whether running `query` reads `grants` (some node with loops)."""
    try:
        conn.execute("SET LOCAL jit = off")
        (plan,) = conn.execute(f"EXPLAIN (ANALYZE, FORMAT JSON) {query}").fetchone()
    finally:
        conn.rollback()

    def nodes(node):
        yield node
        for child in node.get("Plans", []):
            yield from nodes(child)

    return any(n.get("Relation Name") == "grants" and n.get("Actual Loops", 0) > 0
               for n in nodes(plan[0]["Plan"]))


class TestFilterDoesNotPayForWhatItDoesNotRead:
    def test_contract_figures_do_not_read_grants(self, seeded):
        assert not _reads_grants(
            seeded, "SELECT * FROM v_coverage WHERE day_window IS NULL AND ledger = 'contracts'")

    def test_a_figure_without_grants_does_not_read_it(self, seeded):
        assert not _reads_grants(
            seeded, "SELECT * FROM v_coverage"
                    " WHERE ledger = 'grants' AND figure = 'days in dead_letter'")

    def test_a_current_rows_figure_does_read_it(self, seeded):
        # So that the checks above do not pass by looking at nothing.
        assert _reads_grants(
            seeded, "SELECT * FROM v_coverage"
                    " WHERE ledger = 'grants' AND figure = 'unattributed grants'")
