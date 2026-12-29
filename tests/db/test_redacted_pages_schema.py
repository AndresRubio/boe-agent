"""The CHECK on the window of `l0_pages` fires, by name. The row carries one record, or
`l0_pages_page_not_empty` would fire first."""

import psycopg
import pytest


pytestmark = pytest.mark.db


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _row(conn, *, day_window: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO l0_pages
              (source, endpoint, day_window, page, content, content_hash,
               records, discarded_records, source_url, parser_version,
               page_size, total_elements)
            VALUES
              ('bdns', 'grants', %s, 0, '[{}]', repeat('a', 64),
               1, 0, 'https://example', 'test/1', 1, 1)
            """,
            (day_window,),
        )
    conn.commit()


class TestTheWindowIsAnIsoDate:
    @pytest.mark.parametrize(
        "day_window",
        ["2025-01-01/2025-01-31", "2025-1-15", "15/01/2025", ""],
    )
    def test_any_other_shape_fails_by_its_name(self, conn, day_window):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _row(conn, day_window=day_window)
        assert exc.value.diag.constraint_name == "l0_pages_window_is_iso_date"
