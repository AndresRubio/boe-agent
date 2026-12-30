"""The whole document store: append only, and the unchanged path emits no SQL.

Unlike `redacted_pages`, no filter runs at the edge: the bytes are the source's and so is the hash."""

import hashlib

import psycopg
import pytest

from boe_agent.db import verbatim_documents as docs
from tests.support.connections import database_instant

pytestmark = pytest.mark.db

DOC = '<?xml version="1.0"?><documento><metadatos/></documento>'


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _save(conn, content=DOC, document_id="BOE-B-2025-8957", day_window="2025-03-12"):
    return docs.save_document(
        conn, source=docs.SOURCE_BOE, endpoint=docs.NOTICE_ENDPOINT,
        day_window=day_window, document_id=document_id,
        content=content, source_url="https://www.boe.es/x",
    )


class TestSaveADocument:
    def test_the_first_time_it_is_new(self, conn):
        assert _save(conn) == "new"

    def test_the_bytes_come_back_identical(self, conn):
        _save(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT content FROM l0_documents")
            assert cur.fetchone()[0] == DOC

    def test_the_hash_is_that_of_the_stored_bytes(self, conn):
        _save(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT content, content_hash FROM l0_documents")
            content, h = cur.fetchone()
        assert h == hashlib.sha256(content.encode("utf-8")).hexdigest()

    def test_the_store_version_is_recorded(self, conn):
        _save(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT parser_version FROM l0_documents")
            assert cur.fetchone()[0] == docs.PARSER_VERSION


class TestRerun:
    def test_the_same_document_writes_nothing(self, conn):
        _save(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT fetched_at FROM l0_documents")
            before = cur.fetchone()[0]
        assert _save(conn) == "unchanged"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(fetched_at) FROM l0_documents")
            n, after = cur.fetchone()
        # No new row and `fetched_at` unmoved.
        assert (n, after) == (1, before)

    def test_the_same_document_does_not_leave_the_read_open(self, conn):
        """`fetched_at` is the start of the transaction, so an open read would date the next document early."""
        _save(conn)
        assert _save(conn) == "unchanged"
        assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE

    def test_a_changed_document_adds_an_observation_and_keeps_the_old_one(self, conn):
        _save(conn)
        assert _save(conn, content=DOC.replace("<metadatos/>", "<metadatos>x</metadatos>")) == "modified"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM l0_documents")
            assert cur.fetchone()[0] == 2

    def test_the_old_observation_keeps_its_bytes(self, conn):
        """The first observation stays, byte for byte, after the source corrects the document."""
        _save(conn)
        changed = DOC.replace("<metadatos/>", "<metadatos>x</metadatos>")
        _save(conn, content=changed)
        with conn.cursor() as cur:
            cur.execute("SELECT content FROM l0_documents ORDER BY id")
            assert [f[0] for f in cur.fetchall()] == [DOC, changed]


class TestCoverage:
    def test_it_returns_the_stored_identifiers_of_the_window(self, conn):
        _save(conn, document_id="BOE-B-2025-1")
        _save(conn, document_id="BOE-B-2025-2")
        assert docs.documents_of(conn, "2025-03-12") == {"BOE-B-2025-1", "BOE-B-2025-2"}

    def test_it_does_not_mix_windows(self, conn):
        _save(conn, document_id="BOE-B-2025-1")
        docs.save_document(
            conn, source=docs.SOURCE_BOE, endpoint=docs.NOTICE_ENDPOINT,
            day_window="2025-06-11", document_id="BOE-B-2025-9",
            content=DOC, source_url="https://x")
        assert docs.documents_of(conn, "2025-03-12") == {"BOE-B-2025-1"}

    def test_the_summary_does_not_count_as_a_notice(self, conn):
        """Coverage is a set difference against the declared notices, and the summary would hide a missing one."""
        docs.save_document(
            conn, source=docs.SOURCE_BOE, endpoint=docs.SUMMARY_ENDPOINT,
            day_window="2025-03-12", document_id="BOE-S-2025-61",
            content=DOC, source_url="https://x")
        _save(conn, document_id="BOE-B-2025-1")
        assert docs.documents_of(conn, "2025-03-12") == {"BOE-B-2025-1"}

    def test_a_window_with_nothing_is_an_empty_set(self, conn):
        assert docs.documents_of(conn, "2025-03-12") == set()


class TestWhatTheSourceCanBreak:
    def test_a_year_that_is_not_the_window_one_is_an_incoherent_document(self, conn):
        """The summary declares the id, so this is an anomaly of the source and an `IngestError`."""
        with pytest.raises(docs.InconsistentDocument):
            _save(conn, document_id="BOE-B-2024-8957")

    def test_a_broken_hash_is_not_disguised_as_a_source_error(self, conn, monkeypatch):
        """It means our function is broken, so it stays raw and out of `IngestError`."""
        monkeypatch.setattr(docs, "document_hash", lambda content: "nope")
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _save(conn)
        assert not isinstance(exc.value, docs.InconsistentDocument)
        assert exc.value.diag.constraint_name == "l0_documents_hash_is_sha256_hex"


class TestReadTheNoticesOfAWindow:
    def test_it_returns_what_is_stored_with_its_provenance(self, conn):
        _save(conn, document_id="BOE-B-2025-1")
        rows = docs.notices_of(conn, "2025-03-12")
        assert [(f[0], f[1], f[2]) for f in rows] == [
            ("BOE-B-2025-1", DOC, "https://www.boe.es/x")
        ]

    def test_of_two_observations_of_the_same_document_it_returns_the_last(self, conn):
        # An L0 row is never replaced, so a corrected document has two. Only the last is projected.
        _save(conn, document_id="BOE-B-2025-1")
        changed_document = DOC.replace("<metadatos/>", "<metadatos>corrected</metadatos>")
        _save(conn, content=changed_document, document_id="BOE-B-2025-1")
        rows = docs.notices_of(conn, "2025-03-12")
        assert len(rows) == 1
        assert rows[0][1] == changed_document

    def test_it_does_not_mix_windows(self, conn):
        _save(conn, document_id="BOE-B-2025-1")
        assert docs.notices_of(conn, "2025-06-11") == []


class TestTouchedWindows:
    def test_touched_windows_sees_the_day_with_a_changed_notice_and_not_the_identical(self, conn):
        day_a, day_b = "2025-03-12", "2025-03-13"
        before = database_instant(conn)
        _save(conn, document_id="BOE-B-2025-1", day_window=day_a)
        _save(conn, document_id="BOE-B-2025-2", day_window=day_b)
        since = database_instant(conn)

        changed = DOC.replace("<metadatos/>", "<metadatos>corrected</metadatos>")
        _save(conn, content=changed, document_id="BOE-B-2025-1", day_window=day_a)
        assert _save(conn, document_id="BOE-B-2025-2", day_window=day_b) == "unchanged"

        assert docs.touched_windows(conn, since=since) == [day_a]
        assert docs.touched_windows(conn, since=before) == [day_a, day_b]
