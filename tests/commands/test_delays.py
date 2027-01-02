"""`python -m boe_agent.commands.delays`: its read-only discipline and the shape of its lines.

The base is migrated and seeded with direct rows. Expected quantiles are computed here with the definition of
`percentile_disc`, not copied from the output.
"""

import math
import re
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from boe_agent.commands import delays
from boe_agent.db import migrations
from boe_agent.sources.bdns import GRANTS_ENDPOINT
from tests.support.network_scanner import imported_network_names
from tests.support.stored_figures import recompute, remove
from tests.support.connections import UnclosableConnection

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/commands-delays"
PARSER_VERSION = "test-commands-delays"


def _seed_grants(conn, day: str, delays_in_days: list[int]) -> None:
    """One current grant per delay, awarded on `day` and registered `delay` days later."""
    granted = date.fromisoformat(day)
    with conn.cursor() as cur:
        for index, delay in enumerate(delays_in_days):
            key = 920_000 + granted.toordinal() % 1_000 * 100 + index
            cur.execute(
                "INSERT INTO grants (id, grant_code, grant_date,"
                " registration_date, beneficiary_nif, beneficiary_raw, person_id,"
                " face_amount, aid_equivalent, aid_exceeds_face_amount, instrument,"
                " instrument_raw, call_id, call_number,"
                " call_title, level1, level2, level3, has_project,"
                " content_hash, row_hash, source_url, parser_version) VALUES"
                " (%s, %s, %s, %s, 'Q2866001G', 'ENTIDAD BENEFICIARIA', 5543201,"
                " %s, %s, false, 1, 'SUBVENCION', 1, 'NC1', 'CONVOCATORIA',"
                " 'ESTADO', 'MINISTERIO DE X', 'DIRECCION GENERAL DE Y', false,"
                " %s, %s, %s, %s)",
                (
                    key,
                    f"V{key}",
                    granted,
                    granted + timedelta(days=delay),
                    Decimal("100.00"),
                    Decimal("100.00"),
                    f"{key:064x}",
                    f"{key:064x}",
                    SOURCE_URL,
                    PARSER_VERSION,
                ),
            )


def _seed_swept_window(conn, day_window: str, fetched: str) -> None:
    """A BDNS L0 page of `day_window`, fetched at noon UTC of `fetched`: the horizon is measured to it."""
    conn.execute(
        "INSERT INTO l0_pages (source, endpoint, day_window, page_size,"
        " total_elements, page, fetched_at, content, content_hash, records,"
        " discarded_records, source_url, parser_version) VALUES"
        " ('bdns', %s, %s, 100, 1, 0, %s, '{}', %s, 1, 0, %s, %s)",
        (GRANTS_ENDPOINT, day_window, f"{fetched}T12:00:00Z",
         f"{abs(hash((day_window, fetched))):064x}", SOURCE_URL, PARSER_VERSION),
    )


def _percentile_disc(field_values: list[int], fraction: float) -> int:
    """`percentile_disc`: the first sorted value whose cumulative position reaches `fraction`."""
    ordered = sorted(field_values)
    return ordered[max(math.ceil(fraction * len(ordered)), 1) - 1]


def _expected_line(month, lags, day_windows, days_in_month, horizon) -> str:
    p90 = _percentile_disc(lags, 0.9)
    horizon_part = (
        "horizon without swept windows" if horizon is None
        else f"horizon {horizon} days"
    )
    line = (
        f"{month}: {len(lags)} grants, delay min {min(lags)}"
        f" · p50 {_percentile_disc(lags, 0.5)} · p90 {p90} · max {max(lags)} days;"
        f" {horizon_part} [{day_windows}/{days_in_month} swept windows]"
    )
    if horizon is not None and p90 >= horizon:
        line += " · p90 CENSORED"
    return line


def _lines(capsys) -> list[str]:
    return [l for l in capsys.readouterr().out.splitlines() if l.strip()]


def _month_lines(capsys) -> list[str]:
    """The month lines of the output, before the grantor sections and the companion figures."""
    return [l for l in _lines(capsys) if re.match(r"[0-9]{4}-[0-9]{2}: ", l)]


@pytest.fixture
def conn(migrated_connection, monkeypatch):
    """Fully migrated connection that `delays` reads."""
    monkeypatch.setattr(delays, "connect_db", lambda: UnclosableConnection(migrated_connection))
    return migrated_connection


LAGS = [0, 54, 151, 616]


class TestTheMonthLine:
    def test_a_month_line_with_uncensored_horizon(self, conn, capsys):
        # The fetch date puts the horizon above the seeded p90: a real quantile, unmarked.
        p90 = _percentile_disc(LAGS, 0.9)
        fetched = date(2025, 1, 31) + timedelta(days=p90 + 10)
        horizon = (fetched - date(2025, 1, 31)).days
        _seed_swept_window(conn, "2025-01-31", fetched.isoformat())
        _seed_grants(conn, "2025-01-10", LAGS)
        conn.commit()  # `read_several` needs no open transaction

        delays._main()

        expected = _expected_line("2025-01", LAGS, 1, 31, horizon)
        assert "CENSORED" not in expected
        assert _month_lines(capsys) == [expected]

    def test_a_p90_reaching_the_horizon_comes_out_censored(self, conn, capsys):
        p90 = _percentile_disc(LAGS, 0.9)
        fetched = date(2025, 1, 31) + timedelta(days=p90)  # horizon == p90
        _seed_swept_window(conn, "2025-01-31", fetched.isoformat())
        _seed_swept_window(conn, "2025-01-01", "2026-09-14")
        _seed_grants(conn, "2025-01-10", LAGS)
        conn.commit()  # `read_several` needs no open transaction

        delays._main()

        expected = _expected_line("2025-01", LAGS, 2, 31, p90)
        assert expected.endswith(" · p90 CENSORED")
        assert _month_lines(capsys) == [expected]

    def test_a_month_without_a_swept_window_says_so(self, conn, capsys):
        _seed_grants(conn, "2025-02-10", [1, 10])
        conn.commit()

        delays._main()

        expected = _expected_line("2025-02", [1, 10], 0, 28, None)
        assert _month_lines(capsys) == [expected]
        assert "horizon without swept windows [0/28 swept windows]" in expected
        assert "CENSORED" not in expected


class TestReadsOnly:

    def test_it_applies_no_migrations_and_exits_zero(self, conn, monkeypatch):
        def _broken(*args, **kwargs):
            raise AssertionError("delays._main must not apply migrations")

        monkeypatch.setattr(migrations, "apply", _broken)
        # Also the name in `delays`: a `from … import apply` would bind the original.
        monkeypatch.setattr(delays, "apply", _broken, raising=False)

        delays._main()  # returns normally: exit 0

    def test_it_imports_nothing_from_the_network(self):
        code = Path(delays.__file__).read_text(encoding="utf-8")
        assert imported_network_names(code) == []
        assert "boe_agent.network" not in code
        assert "import network" not in code


# --- per grantor, and the companion figures --------------------------------------

COLUMN_HEADER = (
    "   grantor_id · grantor · grants · min_delay · delay_p50"
    " · delay_p90 · max_delay · p90_censored"
)

#: February: one grantor with 3 of the month's 4 grants, no swept window. March: 2 grants, no grantor.
MONTHS = [
    ("2025-02", 4, 1, 1, 3, 3, 0, 28, None, None),
    ("2025-03", 2, 0, 0, 1, 1, 31, 31, 200, False),
]
BY_GRANTOR = [
    ("2025-02", 7, "ESTADO", "ministerio uno", "direccion general uno", 3, 1, 1, 3, 3,
     None, None),
]
COMPANIONS = [
    ("grants", "negative delay", 0, 6, "current grants"),
    ("grants", "grantor missing from grantors", 3, 6, "current grants"),
    ("contracts", "contract without a buyer", 0, 9, "current contracts"),
]


def _january_with_twenty_two() -> tuple[tuple, list[tuple]]:
    """January with 22 grantors and 30 grants: the first with 9 (p90 40 against a horizon of 30,
    censored), the other 21 with one each (p90 1), already in query order."""
    month = ("2025-01", 30, 0, 1, 40, 90, 31, 31, 30, True)
    rows = [("2025-01", 100, "LOCAL", "ayuntamiento cero", None, 9, 0, 5, 40, 90, 30, True)]
    rows += [("2025-01", 101 + i, "LOCAL", f"ayuntamiento {i + 1}", None, 1, 1, 1, 1, 1, 30,
              False) for i in range(21)]
    return month, rows


class TestByGrantor:
    def test_after_months_a_section_per_month_and_companions_last(self):
        lines = delays.delay_lines(delays.Reading(MONTHS, BY_GRANTOR, COMPANIONS))

        assert lines == [
            "2025-02: 4 grants, delay min 1 · p50 1 · p90 3 · max 3 days;"
            " horizon without swept windows [0/28 swept windows]",
            "2025-03: 2 grants, delay min 0 · p50 0 · p90 1 · max 1 days;"
            " horizon 200 days [31/31 swept windows]",
            "## delay per grantor, 2025-02: 1 grantor with 3/4 of the month's grants;"
            " horizon without swept windows [0/28 swept windows]",
            COLUMN_HEADER,
            "   7 · ESTADO › ministerio uno › direccion general uno · 3 · 1 · 1 · 3 · 3 · -",
            "## delay per grantor, 2025-03: 0 grantors with 0/2 of the month's grants;"
            " horizon 200 days [31/31 swept windows]",
            "   (no rows)",
            "companion figures [grants]:",
            "   negative delay: 0/6 = 0.000%  [current grants]",
            "   grantor missing from grantors: 3/6 = 50.000%  [current grants]",
        ]

    def test_a_month_over_twenty_grantors_is_cut_and_says_so(self):
        month, rows = _january_with_twenty_two()
        lines = delays.delay_lines(delays.Reading([month], rows, []))

        section = lines[lines.index(COLUMN_HEADER) - 1:]
        assert section[0] == (
            "## delay per grantor, 2025-01: 22 grantors with 30/30 of the month's grants;"
            " horizon 30 days [31/31 swept windows]"
        )
        printed_rows = section[2:2 + delays.MAX_ROWS]
        assert printed_rows[0] == "   100 · LOCAL › ayuntamiento cero · 9 · 0 · 5 · 40 · 90 · yes"
        assert printed_rows[-1] == "   119 · LOCAL › ayuntamiento 19 · 1 · 1 · 1 · 1 · 1 · no"
        # The first 20 add 9 + 19 = 28 of the 30.
        assert section[2 + delays.MAX_ROWS:] == [
            "   … and 2 more rows",
            "   grants in the 20 rows: 28/30 = 93.333%"
            "  [grants of the month with a grantor]",
            "companion figures [grants]:",
        ]

    def test_the_shown_share_is_over_grants_with_a_grantor(self):
        # With two grants without a grantor (32 in the month) the header says 30/32 and the share of the
        # 20 rows 28/30: its population is the grants with a grantor.
        month, rows = _january_with_twenty_two()
        month = (month[0], 32, *month[2:])
        lines = delays.delay_lines(delays.Reading([month], rows, []))

        assert any(l.startswith("## delay per grantor, 2025-01: 22 grantors with 30/32 ")
                   for l in lines)
        assert "   grants in the 20 rows: 28/30 = 93.333%" \
            "  [grants of the month with a grantor]" in lines

    def test_twenty_grantors_fit_without_a_footer(self):
        month, rows = _january_with_twenty_two()
        month = (month[0], 28, *month[2:])
        lines = delays.delay_lines(delays.Reading([month], rows[:20], []))

        assert lines[-2] == "   119 · LOCAL › ayuntamiento 19 · 1 · 1 · 1 · 1 · 1 · no"
        assert lines[-1] == "companion figures [grants]:"

    def test_no_delay_line_carries_a_percentage(self):
        # The only two `%` are pairs with their population: the rows shown and the companion figures.
        month, rows = _january_with_twenty_two()
        lines = delays.delay_lines(
            delays.Reading([month, *MONTHS], rows + BY_GRANTOR, COMPANIONS))
        with_percentage = [l for l in lines if "%" in l]
        assert with_percentage == [
            "   grants in the 20 rows: 28/30 = 93.333%"
            "  [grants of the month with a grantor]",
            "   negative delay: 0/6 = 0.000%  [current grants]",
            "   grantor missing from grantors: 3/6 = 50.000%  [current grants]",
        ]


class TestTheWholeReport:
    def test_grantors_come_out_by_grants_then_by_id(self, conn, capsys):
        from tests.db.test_grantor_delay import ONE, TWO, _grantor, _of
        from tests.db.test_views import _grants_with_delays
        from tests.db.test_views import _seed_grants as _seed

        three = ("LOCAL", "AYUNTAMIENTO TRES", None)
        one, two, other = _grantor(conn, ONE), _grantor(conn, TWO), _grantor(conn, three)
        _seed(conn, [
            *_of(ONE, _grants_with_delays([("2025-01-10", [4])])),
            *_of(TWO, _grants_with_delays([("2025-01-11", [2, 6])], since=10)),
            *_of(three, _grants_with_delays([("2025-01-12", [1, 9])], since=20)),
        ])
        conn.commit()

        delays._main()

        lines = _lines(capsys)
        index = lines.index(COLUMN_HEADER)
        assert lines[index - 1].startswith(
            "## delay per grantor, 2025-01: 3 grantors with 5/5 of the month's grants;")
        assert [l.split(" · ")[0].strip() for l in lines[index + 1:index + 4]] == [
            str(two), str(other), str(one)]
        assert lines[index + 1] == (
            f"   {two} · autonomica › comunidad dos › consejeria dos · 2 · 2 · 2 · 6 · 6 · -")
        assert lines[index + 4] == "companion figures [grants]:"
        assert "   grantor missing from grantors: 0/5 = 0.000%  [current grants]" in (
            lines[index + 5:])


class TestStoredFigures:
    """`saved` reads the companion figures from `mv_coverage`. The delay views stay live. The seed
    comes after migrating, so without `recompute` the stored view holds the rows of an empty database."""

    @pytest.fixture
    def recomputed(self, conn):
        _seed_swept_window(conn, "2025-01-31", "2025-06-30")
        _seed_grants(conn, "2025-01-10", LAGS)
        conn.commit()
        recompute(conn)
        return conn

    def test_the_stored_companions_are_the_live_ones(self, recomputed):
        stored = delays.read_delays(recomputed, saved=True)
        assert stored == delays.read_delays(recomputed)
        assert stored.months and stored.companions

    def test_without_saved_it_does_not_read_the_stored_view(self, recomputed):
        before = delays.read_delays(recomputed, saved=True)
        _seed_grants(recomputed, "2025-01-11", [3])
        recomputed.commit()
        assert delays.read_delays(recomputed).companions != before.companions
        after = delays.read_delays(recomputed, saved=True)
        assert after.companions == before.companions
        # The delays are never stored: the new grant is in the month's count at once.
        assert after.months != before.months

    def test_the_stored_one_does_not_read_the_live_view(self, recomputed):
        before = delays.read_delays(recomputed)
        recomputed.execute("ALTER VIEW v_coverage RENAME TO renamed_v_coverage")
        recomputed.commit()
        assert delays.read_delays(recomputed, saved=True) == before

    def test_without_the_stored_view_it_names_it(self, recomputed):
        remove(recomputed)
        with pytest.raises(migrations.IncompleteSchema, match="mv_coverage"):
            delays.read_delays(recomputed, saved=True)
        # A live read does not need the stored view.
        assert delays.read_delays(recomputed).companions
