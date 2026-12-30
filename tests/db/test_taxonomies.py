"""Schema and loading of the 8 taxonomies: append-only versioning."""

import json
from pathlib import Path

import httpx
import psycopg
import pytest
from psycopg import sql

from boe_agent.commands.taxonomies import load_all
from boe_agent.db import taxonomies
from boe_agent.db.taxonomies import (
    PARSER_VERSION,
    SHRINKAGE_THRESHOLD,
    BrokenHierarchy,
    BatchWithDuplicateId,
    ShrunkBatch,
    EmptyBatch,
    load,
    content_hash_of,
)
from boe_agent.sources import bdns
from boe_agent.network.client import Client, InvalidResponse

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

SOURCE_URL = "https://www.infosubvenciones.es/bdnstrans/api/finalidades"


def _purposes() -> list[dict]:
    """A fresh copy of the fixture, so a test can edit its records."""
    return json.loads((FIXTURES / "purposes.json").read_text(encoding="utf-8"))


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


_COMMON_COLUMNS = (
    "id",
    "description",
    "content_hash",
    "valid_from",
    "valid_to",
    "ingested_at",
    "source_url",
    "parser_version",
)


def _rows(conn, table_name: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT {} FROM {} ORDER BY id, valid_from").format(
                sql.SQL(", ").join(sql.Identifier(c) for c in _COMMON_COLUMNS),
                sql.Identifier(table_name),
            )
        )
        columns = [d.name for d in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]


class TestContentHash:
    def test_stable_against_key_order(self):
        assert content_hash_of({"a": 1, "b": 2}) == content_hash_of({"b": 2, "a": 1})

    def test_a_stored_region_row_keeps_its_hash(self):
        """The hash covers the Spanish keys of the node, so renaming one would re-version every row."""
        node = {"id": 1, "descripcion": "ES - ESPAÑA ", "id_padre": None, "nivel": 0}
        assert content_hash_of(node) == "a91e366b98e34da20a43bbec0fe7bcb5b2c7625db43abc9acab5e13ae28ba50c"

@pytest.mark.db
class TestLoad:
    def test_the_initial_load_produces_current_rows_for_each_record(self, conn):
        records = _purposes()

        result = load(conn, "purposes", records, SOURCE_URL)

        assert result == {
            "new": 21,
            "modified": 0,
            "unchanged": 0,
            "tombstones": 0,
        }
        rows = _rows(conn, "purposes")
        assert len(rows) == 21
        assert all(f["valid_to"] is None for f in rows)
        # The lineage columns are why the table exists.
        assert rows[0]["source_url"] == SOURCE_URL
        assert rows[0]["parser_version"] == PARSER_VERSION

    def test_an_identical_reload_touches_nothing(self, conn):
        records = _purposes()
        load(conn, "purposes", records, SOURCE_URL)
        before = {f["id"]: f["ingested_at"] for f in _rows(conn, "purposes")}

        result = load(conn, "purposes", _purposes(), SOURCE_URL)

        assert result == {
            "new": 0,
            "modified": 0,
            "unchanged": 21,
            "tombstones": 0,
        }
        after = {f["id"]: f["ingested_at"] for f in _rows(conn, "purposes")}
        assert after == before

    def test_editing_a_description_produces_two_versions(self, conn):
        records = _purposes()
        load(conn, "purposes", records, SOURCE_URL)

        edited = _purposes()
        edited_id = edited[0]["id"]
        original_description = edited[0]["descripcion"]
        new_description = original_description + " (revised)"
        edited[0]["descripcion"] = new_description

        result = load(conn, "purposes", edited, SOURCE_URL)

        assert result == {
            "new": 0,
            "modified": 1,
            "unchanged": 20,
            "tombstones": 0,
        }
        versions = [f for f in _rows(conn, "purposes") if f["id"] == edited_id]
        assert len(versions) == 2
        closed = [f for f in versions if f["valid_to"] is not None]
        current = [f for f in versions if f["valid_to"] is None]
        assert len(closed) == 1
        assert len(current) == 1
        assert current[0]["description"] == new_description
        # The closed row keeps the old content: overwriting it would pass the checks above.
        assert closed[0]["description"] == original_description
        assert closed[0]["content_hash"] != current[0]["content_hash"]

    def test_a_duplicate_id_in_the_same_batch_raises_and_writes_nothing(self, conn):
        records = _purposes()
        with_duplicate_id = records + [dict(records[0])]

        with pytest.raises(BatchWithDuplicateId):
            load(conn, "purposes", with_duplicate_id, SOURCE_URL)

        assert _rows(conn, "purposes") == []

    def test_an_empty_batch_raises_and_does_not_tombstone_the_whole_dimension(self, conn):
        """The source can answer 200 with an empty array, which must not read as "every id was withdrawn"."""
        records = _purposes()
        load(conn, "purposes", records, SOURCE_URL)
        before = _rows(conn, "purposes")

        with pytest.raises(EmptyBatch):
            load(conn, "purposes", [], SOURCE_URL)

        # It must raise before touching the database.
        assert _rows(conn, "purposes") == before
        current_rows = [f for f in _rows(conn, "purposes") if f["valid_to"] is None]
        assert len(current_rows) == 21

    def test_an_empty_batch_over_an_empty_table_also_raises(self, conn):
        """None of the eight endpoints is legitimately empty."""
        with pytest.raises(EmptyBatch):
            load(conn, "purposes", [], SOURCE_URL)

        assert _rows(conn, "purposes") == []

    def test_a_shrunk_batch_raises_and_writes_nothing(self, conn):
        """The batch is not empty, so only the shrinkage guard keeps the other 18 rows."""
        records = _purposes()
        load(conn, "purposes", records, SOURCE_URL)
        before = _rows(conn, "purposes")

        first_three = records[:3]

        with pytest.raises(ShrunkBatch):
            load(conn, "purposes", first_three, SOURCE_URL)

        assert _rows(conn, "purposes") == before
        current_rows = [f for f in _rows(conn, "purposes") if f["valid_to"] is None]
        assert len(current_rows) == 21

    def test_a_batch_just_below_the_threshold_is_refused(self, conn):
        """16 is below 0.8 * 21 = 16.8."""
        records = _purposes()
        load(conn, "purposes", records, SOURCE_URL)

        with pytest.raises(ShrunkBatch):
            load(conn, "purposes", records[:16], SOURCE_URL)

    def test_a_batch_right_at_the_threshold_is_accepted(self, conn):
        """17 is just above 0.8 * 21 = 16.8."""
        records = _purposes()
        load(conn, "purposes", records, SOURCE_URL)

        result = load(conn, "purposes", records[:17], SOURCE_URL)

        assert result["tombstones"] == 4
        current_rows = [f for f in _rows(conn, "purposes") if f["valid_to"] is None]
        assert len(current_rows) == 17

    def test_losing_a_row_within_the_threshold_is_accepted_and_tombstones_one(self, conn):
        records = _purposes()
        load(conn, "purposes", records, SOURCE_URL)

        result = load(conn, "purposes", records[:20], SOURCE_URL)

        assert result == {
            "new": 0,
            "modified": 0,
            "unchanged": 20,
            "tombstones": 1,
        }
        current_rows = [f for f in _rows(conn, "purposes") if f["valid_to"] is None]
        assert len(current_rows) == 20

    def test_the_initial_load_is_not_subject_to_the_shrinkage_threshold(self, conn):
        """On an empty table the threshold is 0, with no special case in the code."""
        result = load(
            conn, "purposes", [{"id": 1, "descripcion": "X"}], SOURCE_URL
        )

        assert result == {
            "new": 1,
            "modified": 0,
            "unchanged": 0,
            "tombstones": 0,
        }

    def test_a_batch_of_the_same_size_with_completely_different_ids_is_refused(self, conn):
        """Counting arrivals instead of survivors would accept it and empty the table."""
        records = _purposes()
        load(conn, "purposes", records, SOURCE_URL)
        before = _rows(conn, "purposes")

        other_ids = [{**r, "id": r["id"] + 100} for r in _purposes()]
        # Not refused for its size, for being empty or for a duplicate id.
        assert len(other_ids) == len(records)
        assert not ({r["id"] for r in other_ids} & {r["id"] for r in records})

        with pytest.raises(ShrunkBatch, match="keeps 0 of the 21"):
            load(conn, "purposes", other_ids, SOURCE_URL)

        assert _rows(conn, "purposes") == before
        current_rows = [f for f in _rows(conn, "purposes") if f["valid_to"] is None]
        assert len(current_rows) == 21

    def test_the_message_tells_a_small_batch_from_a_batch_with_other_ids(self, conn):
        records = _purposes()
        load(conn, "purposes", records, SOURCE_URL)

        with pytest.raises(ShrunkBatch, match="enough in number"):
            load(
                conn,
                "purposes",
                [{**r, "id": r["id"] + 100} for r in _purposes()],
                SOURCE_URL,
            )

        with pytest.raises(ShrunkBatch, match="in total"):
            load(conn, "purposes", records[:16], SOURCE_URL)

    def test_renaming_ids_within_the_threshold_is_accepted(self, conn):
        """81% of the current ids survive: 4 are added and 4 withdrawn."""
        records = _purposes()
        load(conn, "purposes", records, SOURCE_URL)

        rotated = records[:17] + [{**r, "id": r["id"] + 100} for r in records[17:]]
        assert len(rotated) == 21

        result = load(conn, "purposes", rotated, SOURCE_URL)

        assert result == {
            "new": 4,
            "modified": 0,
            "unchanged": 17,
            "tombstones": 4,
        }

    def test_removing_a_record_from_the_batch_tombstones_it(self, conn):
        records = _purposes()
        load(conn, "purposes", records, SOURCE_URL)

        removed_id = records[0]["id"]
        remaining = [r for r in _purposes() if r["id"] != removed_id]

        result = load(conn, "purposes", remaining, SOURCE_URL)

        assert result == {
            "new": 0,
            "modified": 0,
            "unchanged": 20,
            "tombstones": 1,
        }
        rows = _rows(conn, "purposes")
        removed_row = [f for f in rows if f["id"] == removed_id]
        assert len(removed_row) == 1
        assert removed_row[0]["valid_to"] is not None
        current_rows = [f for f in rows if f["valid_to"] is None]
        assert len(current_rows) == 20

    def test_a_connection_in_autocommit_raises(self, conn):
        conn.autocommit = True

        with pytest.raises(ValueError):
            load(conn, "purposes", _purposes(), SOURCE_URL)

    def test_the_partial_index_refuses_a_second_current_row_for_the_same_id(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO purposes "
                "(id, description, content_hash, source_url, parser_version) "
                "VALUES (%s, %s, %s, %s, %s)",
                (1, "first version", "hash-1", SOURCE_URL, "test"),
            )

            with pytest.raises(psycopg.errors.UniqueViolation):
                cur.execute(
                    "INSERT INTO purposes "
                    "(id, description, content_hash, source_url, parser_version) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (1, "second version, also current", "hash-2", SOURCE_URL, "test"),
                )
        conn.rollback()


def _valid_tree() -> list[dict]:
    """Six rows, so that dropping one root (5 of 6) passes the shrinkage guard and reaches the hierarchy check."""
    return [
        {"id": 1, "descripcion": "Root A", "id_padre": None, "nivel": 0},
        {"id": 2, "descripcion": "Child A1", "id_padre": 1, "nivel": 1},
        {"id": 3, "descripcion": "Child A2", "id_padre": 1, "nivel": 1},
        {"id": 4, "descripcion": "Root B", "id_padre": None, "nivel": 0},
        {"id": 5, "descripcion": "Root C", "id_padre": None, "nivel": 0},
        {"id": 6, "descripcion": "Root D", "id_padre": None, "nivel": 0},
    ]


_REGION_COLUMNS = _COMMON_COLUMNS + ("parent_id", "level")


def _region_rows(conn) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT {} FROM regions ORDER BY id, valid_from").format(
                sql.SQL(", ").join(sql.Identifier(c) for c in _REGION_COLUMNS)
            )
        )
        columns = [d.name for d in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]


@pytest.mark.db
class TestBrokenHierarchy:
    def test_tombstoning_a_parent_without_its_children_raises_and_writes_nothing(self, conn):
        tree = _valid_tree()
        load(conn, "regions", tree, SOURCE_URL)
        before = _region_rows(conn)

        without_root_a = [r for r in tree if r["id"] != 1]
        # Check the batch passes the shrinkage guard, so the failure is the hierarchy.
        assert len(without_root_a) >= SHRINKAGE_THRESHOLD * len(tree)

        with pytest.raises(BrokenHierarchy):
            load(conn, "regions", without_root_a, SOURCE_URL)

        assert _region_rows(conn) == before

    def test_a_full_regions_load_does_not_raise(self, conn):
        result = load(conn, "regions", _valid_tree(), SOURCE_URL)

        assert result == {
            "new": 6,
            "modified": 0,
            "unchanged": 0,
            "tombstones": 0,
        }

    def test_a_child_with_a_never_present_parent_id_is_refused(self, conn):
        with_phantom_parent = [
            {"id": 1, "descripcion": "Root A", "id_padre": None, "nivel": 0},
            {"id": 2, "descripcion": "Ghost child", "id_padre": 999, "nivel": 1},
        ]

        with pytest.raises(BrokenHierarchy):
            load(conn, "regions", with_phantom_parent, SOURCE_URL)

        assert _rows(conn, "regions") == []

    def test_a_batch_without_the_parent_id_key_does_not_switch_off_the_check(self, conn):
        """The check depends on the table's columns, not on the keys of the batch."""
        root_without_the_key = [
            {"id": 1, "descripcion": "Root A", "nivel": 0},
            {"id": 2, "descripcion": "Ghost child", "id_padre": 999, "nivel": 1},
        ]
        assert "id_padre" not in root_without_the_key[0]

        with pytest.raises(BrokenHierarchy, match="orphan"):
            load(conn, "regions", root_without_the_key, SOURCE_URL)

        assert _rows(conn, "regions") == []

    def test_regions_checks_the_hierarchy_even_if_no_record_has_a_parent_id(
        self, conn, monkeypatch
    ):
        """A spy, because it must be shown that the check runs, not only that it does not fail."""
        calls = []
        original = taxonomies._verify_hierarchy

        def spy(cur, table_name, sql_table):
            calls.append(table_name)
            return original(cur, table_name, sql_table)

        monkeypatch.setattr(taxonomies, "_verify_hierarchy", spy)

        without_the_key = [
            {"id": 1, "descripcion": "Root A", "nivel": 0},
            {"id": 4, "descripcion": "Root B", "nivel": 0},
        ]

        result = load(conn, "regions", without_the_key, SOURCE_URL)

        assert result["new"] == 2
        assert calls == ["regions"]

    def test_a_cycle_without_root_is_refused(self, conn):
        """Both rows have a current parent and survive, so only the `level` rule can catch it."""
        tree = [
            {"id": 1, "descripcion": "Root", "id_padre": None, "nivel": 0},
            {"id": 2, "descripcion": "Child", "id_padre": 1, "nivel": 1},
        ]
        load(conn, "regions", tree, SOURCE_URL)
        before = _region_rows(conn)

        cycle = [
            {"id": 1, "descripcion": "Root", "id_padre": 2, "nivel": 0},
            {"id": 2, "descripcion": "Child", "id_padre": 1, "nivel": 1},
        ]
        # Neither the shrinkage nor the orphan guard can refuse it.
        assert {r["id"] for r in cycle} == {r["id"] for r in tree}

        with pytest.raises(BrokenHierarchy, match="level"):
            load(conn, "regions", cycle, SOURCE_URL)

        assert _region_rows(conn) == before

    def test_re_rooting_a_row_while_keeping_its_level_is_refused(self, conn):
        tree = _valid_tree()
        load(conn, "regions", tree, SOURCE_URL)
        before = _region_rows(conn)

        re_rooted = [
            {**r, "id_padre": None} if r["id"] == 2 else r for r in _valid_tree()
        ]
        assert re_rooted[1] == {
            "id": 2,
            "descripcion": "Child A1",
            "id_padre": None,
            "nivel": 1,
        }

        with pytest.raises(BrokenHierarchy, match="level"):
            load(conn, "regions", re_rooted, SOURCE_URL)

        assert _region_rows(conn) == before

    def test_re_rooting_a_row_while_updating_its_level_is_accepted(self, conn):
        load(conn, "regions", _valid_tree(), SOURCE_URL)

        re_rooted = [
            {**r, "id_padre": None, "nivel": 0} if r["id"] == 2 else r
            for r in _valid_tree()
        ]

        result = load(conn, "regions", re_rooted, SOURCE_URL)

        assert result == {
            "new": 0,
            "modified": 1,
            "unchanged": 5,
            "tombstones": 0,
        }


#: Records per taxonomy as captured in tests/fixtures/ on 2026-09-11. For `regions` it is the flattened
#: nodes (153), not the roots (30).
EXPECTED_COUNTS = {
    "purposes": 21,
    "instruments": 6,
    "activities": 22,
    "regions": 153,
    "beneficiary_types": 5,
    "objectives": 186,
    "regulations": 9,
    "sectors": 24,
}


#: Table name by the last segment of its endpoint, which BDNS names in Spanish.
_TABLE_BY_ENDPOINT = {bdns.taxonomy_url(name).rsplit("/", 1)[-1]: name for name in bdns.TAXONOMIES}


def _fixtures_server(requested: list | None = None):
    """Serves the eight taxonomies by path, so that asking for one twice would show."""

    def handler(request):
        name = _TABLE_BY_ENDPOINT[request.url.path.rsplit("/", 1)[-1]]
        if requested is not None:
            requested.append(name)
        return httpx.Response(
            200, content=(FIXTURES / f"{name}.json").read_bytes()
        )

    return handler


@pytest.mark.db
class TestLoadAll:
    def test_it_loads_the_eight_dimensions_with_their_shape_and_provenance(self, conn):
        completed = []
        requested: list = []

        with Client(
            transport=httpx.MockTransport(_fixtures_server(requested)),
            retries=1,
        ) as client:
            results = load_all(
                conn,
                client,
                on_complete=lambda table_name, counters: completed.append(
                    (table_name, counters)
                ),
            )

        assert requested == list(bdns.TAXONOMIES)
        assert list(results) == list(bdns.TAXONOMIES)
        assert [table_name for table_name, _ in completed] == list(bdns.TAXONOMIES)

        for table_name, expected in EXPECTED_COUNTS.items():
            assert results[table_name]["new"] == expected, table_name
            rows = _rows(conn, table_name)
            assert len(rows) == expected, table_name
            assert all(f["valid_to"] is None for f in rows), table_name
            assert all(f["description"] for f in rows), table_name
            assert all(f["parser_version"] == PARSER_VERSION for f in rows), table_name
            # The stored URL must replay the request made, `vpd=GE` included: without the parameter `purposes`
            # answers 400.
            for row in rows:
                assert "vpd=GE" in row["source_url"], table_name
                assert row["source_url"].startswith(
                    bdns.taxonomy_url(table_name)
                ), table_name

        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM regions "
                "WHERE valid_to IS NULL AND parent_id IS NULL"
            )
            (roots,) = cur.fetchone()
            cur.execute("SELECT max(level) FROM regions WHERE valid_to IS NULL")
            (depth,) = cur.fetchone()
        assert roots == 30
        assert depth == 3

    def test_a_failure_halfway_does_not_hide_the_tables_that_did_load(self, conn):
        """`load` commits per table, so the caller must hear about each one as it goes."""
        completed = []

        def server(request):
            name = _TABLE_BY_ENDPOINT[request.url.path.rsplit("/", 1)[-1]]
            if name == "regions":  # The 4th of the 8.
                return httpx.Response(500, content=b"Internal Server Error")
            return httpx.Response(
                200, content=(FIXTURES / f"{name}.json").read_bytes()
            )

        with Client(transport=httpx.MockTransport(server), retries=1) as client:
            with pytest.raises(InvalidResponse):
                load_all(
                    conn,
                    client,
                    on_complete=lambda table_name, counters: completed.append(
                        (table_name, counters)
                    ),
                )

        assert [table_name for table_name, _ in completed] == [
            "purposes",
            "instruments",
            "activities",
        ]
        assert dict(completed)["activities"]["new"] == 22
        assert len(_rows(conn, "activities")) == 22
        assert _rows(conn, "regions") == []


@pytest.mark.db
class TestTemporalCoherence:
    @pytest.mark.parametrize("table_name", bdns.TAXONOMIES)
    def test_a_version_cannot_close_before_it_opens(self, conn, table_name):
        """All eight tables, because the constraint of 0003 is added one by one."""
        record = {"id": 1, "descripcion": "X"}
        if table_name == "regions":
            record = {"id": 1, "descripcion": "X", "id_padre": None, "nivel": 0}
        load(conn, table_name, [record], SOURCE_URL)

        with conn.cursor() as cur:
            with pytest.raises(psycopg.errors.CheckViolation):
                cur.execute(
                    sql.SQL(
                        "UPDATE {} SET valid_to = valid_from - interval '1 second'"
                    ).format(sql.Identifier(table_name))
                )
        conn.rollback()

    def test_closing_a_version_at_the_same_instant_is_legal(self, conn):
        """`now()` is the start of the transaction, so both columns can hold one instant."""
        load(conn, "purposes", [{"id": 1, "descripcion": "X"}], SOURCE_URL)

        with conn.cursor() as cur:
            cur.execute("UPDATE purposes SET valid_to = valid_from")
        conn.commit()

        (row,) = _rows(conn, "purposes")
        assert row["valid_to"] == row["valid_from"]
