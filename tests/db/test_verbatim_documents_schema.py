"""Every CHECK of `l0_documents` fires, by name, and each is classified. The INSERTs are raw, since the
column is what is under test.

Each case breaks one CHECK: a row breaking several is reported under the first by constraint name."""

import psycopg
import pytest

from boe_agent.db import verbatim_documents as docs

pytestmark = pytest.mark.db

HASH_OK = "a" * 64


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _row(conn, **changes):
    row = {
        "source": "boe", "endpoint": "notice", "day_window": "2025-03-12",
        "document_id": "BOE-B-2025-8957", "content": "<document/>",
        "content_hash": HASH_OK, "source_url": "https://x", "parser_version": "v1",
    }
    row.update(changes)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_documents (source, endpoint, day_window, document_id,"
            " content, content_hash, source_url, parser_version)"
            " VALUES (%(source)s, %(endpoint)s, %(day_window)s, %(document_id)s,"
            " %(content)s, %(content_hash)s, %(source_url)s, %(parser_version)s)",
            row,
        )


class TestValidRowGetsIn:
    """The control: without it the refusals below could be for anything else."""

    def test_a_notice_goes_in(self, conn):
        _row(conn)

    def test_a_summary_goes_in(self, conn):
        _row(conn, endpoint="summary", document_id="BOE-S-2025-61")


class TestEveryCheckFires:
    @pytest.mark.parametrize(
        "changes, constraint_name",
        [
            ({"content_hash": "nope"}, "l0_documents_hash_is_sha256_hex"),
            ({"content": ""}, "l0_documents_content_not_empty"),
            # It also breaks the prefix one, which cannot be helped since that one demands a known endpoint.
            # Postgres reports this one by name order, so renaming either would matter.
            ({"endpoint": "other", "document_id": "BOE-B-2025-1"},
             "l0_documents_endpoint_known"),
            ({"endpoint": "summary", "document_id": "BOE-B-2025-1"},
             "l0_documents_prefix_matches_endpoint"),
            # `'2025-3-12'` keeps the year, so only the shape of the date breaks.
            ({"day_window": "2025-3-12"}, "l0_documents_window_is_iso_date"),
            ({"document_id": "BOE-B-2024-8957"},
             "l0_documents_year_matches_window"),
        ],
    )
    def test_the_named_constraint_is_the_one_that_fires(self, conn, changes, constraint_name):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, **changes)
        assert exc.value.diag.constraint_name == constraint_name


class TestTheGrainIsDeclaredInTheSchema:
    def test_the_same_observation_twice_collides_with_the_grain(self, conn):
        """`fetched_at` takes `now()`, the start of the transaction, so two INSERTs in one transaction collide."""
        _row(conn)
        with pytest.raises(psycopg.errors.UniqueViolation) as exc:
            _row(conn)
        assert exc.value.diag.constraint_name == "l0_documents_grain"


class TestConstraintsAreClassified:
    def test_none_is_left_unclassified(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint c"
                " JOIN pg_class t ON t.oid = c.conrelid"
                " WHERE t.relname = 'l0_documents' AND c.contype = 'c'"
            )
            in_the_database = {f[0] for f in cur.fetchall()}
        classified = docs._SOURCE_CHECKS | docs._CHECKS_OF_THIS_CODE
        assert in_the_database == classified, (
            "every CHECK must say whether the source can violate it or only "
            "our code, or a bug would pass through "
            "`except IngestError` and the run would go on broken"
        )

    def test_the_two_families_are_disjoint(self):
        assert not (docs._SOURCE_CHECKS & docs._CHECKS_OF_THIS_CODE)
