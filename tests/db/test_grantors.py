"""The grantor projection: current `grants` into `grantors` and `grantor_spellings`.

Each test seeds its own rows. The triples are synthetic because the two fragile forms
have no natural instance in the fixtures: a NULL `level2`, and two `invente_code`s in
one grantor. A NULL `level3` is real (12 of the 421 measured grantors).
"""

import inspect
from decimal import Decimal
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

from boe_agent.db import grantors
from boe_agent.db.grantors import (
    LOCK_KEY,
    GRANTORS_POPULATION,
    GRANTORS_SHRINKAGE_THRESHOLD,
    project_grantors,
)
from boe_agent.db.dimension import ShrunkDimension, EmptyDimension
from boe_agent.domain.share import Share
from tests.support.grants import tombstone_where

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/grantors"
PARSER_VERSION = "test-grantors"

#: `(level1, level2, level3, invente_code)`. A NULL `level3` and a NULL `level2` are
#: where a comparison with `=` instead of `IS NOT DISTINCT FROM` passes on nothing.
MEASURED_TRIPLES = [
    ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Y", "E00123456"),
    ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Z", None),
    ("ESTADO", "MINISTERIO DE X", None, None),
    ("AUTONOMICA", None, "CONSEJERIA DE W", None),
    ("LOCAL", "AYUNTAMIENTO DE MACASTRE", "INTERVENCION", None),
]


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


def _grant_row(identifier, level1, level2, level3, code, amount=Decimal("100.00")):
    """One current grant. The columns this projection ignores carry the least the
    CHECKs accept."""
    return {
        "id": identifier,
        "grant_code": f"C{identifier}",
        "grant_date": "2025-01-15",
        "registration_date": "2025-01-16",
        "beneficiary_nif": "Q2866001G",
        "beneficiary_raw": "BENEFICIARY ENTITY",
        "person_id": 5_543_201,
        "face_amount": amount,
        "aid_equivalent": amount,
        "aid_exceeds_face_amount": False,
        "instrument": 1,
        "instrument_raw": "SUBVENCION",
        "call_id": 1,
        "call_number": "NC1",
        "call_title": "CONVOCATORIA",
        "co_official_description": None,
        "level1": level1,
        "level2": level2,
        "level3": level3,
        "invente_code": code,
        "url_br": None,
        "has_project": False,
        "content_hash": f"{identifier:064x}",
        "row_hash": f"{identifier:064x}",
        "source_url": SOURCE_URL,
        "parser_version": PARSER_VERSION,
    }


def _insert_grants(conn, rows) -> None:
    columns = list(rows[0])
    placeholders = ", ".join(f"%({c})s" for c in columns)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO grants ({', '.join(columns)}) VALUES ({placeholders})",
            rows,
        )


def _seed_grants(conn, triples, occurrences=1) -> None:
    """Writes `occurrences` current grants per triple, with ids `1000 * n + k`."""
    _insert_grants(
        conn,
        [
            _grant_row(sort_order * 1000 + repetition + 1, *triple)
            for sort_order, triple in enumerate(triples)
            for repetition in range(occurrences)
        ],
    )


def _one(conn, query: str, parameters=()):
    with conn.cursor() as cur:
        cur.execute(query, parameters)
        return cur.fetchone()[0]


def _everything(conn, query: str, parameters=()):
    with conn.cursor() as cur:
        cur.execute(query, parameters)
        return cur.fetchall()


def _lock_is_free(conn, container_dsn) -> bool:
    """Whether a second connection to the same database can take the lock."""
    fragments = urlsplit(container_dsn)
    url = urlunsplit(fragments._replace(path=f"/{conn.info.dbname}"))
    with psycopg.connect(url) as another:
        row = another.execute(
            "SELECT pg_try_advisory_xact_lock(%s)", (LOCK_KEY,)
        ).fetchone()
        another.rollback()
    return row == (True,)


class TestTheRawTripleAlwaysHasAGrantor:
    def test_coverage_of_one_hundred_percent_by_construction(self, conn):
        # With `=` this query passes on nothing over the grantors with a NULL `level3`.
        _seed_grants(conn, MEASURED_TRIPLES)
        project_grantors(conn)
        orphans = _one(
            conn,
            """
            SELECT count(*) FROM grants c
            WHERE c.valid_to IS NULL AND NOT EXISTS (
              SELECT 1 FROM grantor_spellings g
              WHERE g.level1_raw = c.level1
                AND g.level2_raw IS NOT DISTINCT FROM c.level2
                AND g.level3_raw IS NOT DISTINCT FROM c.level3)
            """,
        )
        assert orphans == 0


class TestTheKeyMergesTheSpellingsAndOnlyThose:
    def test_two_spellings_of_the_same_are_one_grantor_with_two_spellings(self, conn):
        # Spaces and case are the only differences `grantor_key` merges.
        _seed_grants(
            conn,
            [
                ("ESTADO", "MINISTERIO DE X", "DIRECCION  GENERAL", None),
                ("estado", "ministerio de x", " direccion general ", None),
            ],
        )
        result = project_grantors(conn)
        assert _one(conn, "SELECT count(*) FROM grantors") == 1
        assert _one(conn, "SELECT spellings FROM grantors") == 2
        assert _one(conn, "SELECT count(*) FROM grantor_spellings") == 2
        assert _one(conn, "SELECT current_grants FROM grantors") == 2
        assert result.grantors_new == 1

    def test_two_different_bodies_are_not_merged(self, conn):
        # Accents, punctuation and word order are kept: two place names, two grantors.
        _seed_grants(
            conn,
            [
                ("LOCAL", "AYUNTAMIENTOS", "ÁLAMO, EL", None),
                ("LOCAL", "AYUNTAMIENTOS", "EL ALAMO", None),
            ],
        )
        project_grantors(conn)
        assert _one(conn, "SELECT count(*) FROM grantors") == 2

    def test_an_absent_level_is_not_an_empty_level(self, conn):
        # The absence marker keeps `(n1, n2, NULL)` apart from `(n1, n2, 'X')`.
        _seed_grants(
            conn,
            [
                ("ESTADO", "MINISTERIO DE X", None, None),
                ("ESTADO", "MINISTERIO DE X", "X", None),
            ],
        )
        project_grantors(conn)
        assert _one(conn, "SELECT count(*) FROM grantors") == 2


class TestAControlCharacterDoesNotStopTheDimension:
    """BDNS publishes tabs and newlines in other texts and JSON allows any control
    character. No level carries one yet, so these are synthetic."""

    @pytest.mark.parametrize("level", range(3), ids=["level1", "level2", "level3"])
    @pytest.mark.parametrize(
        "character", ["\t", "\n", "\r", "\x01"], ids=["tab", "lf", "cr", "soh"]
    )
    def test_it_is_written_as_is_and_its_grant_finds_its_grantor(
        self, conn, level, character
    ):
        triple = ["ESTADO", "MINISTERIO", "DIRECCION"]
        triple[level] = f"{triple[level]}{character}X"
        _seed_grants(conn, [(*triple, None)])

        project_grantors(conn)

        assert _everything(
            conn, "SELECT level1_raw, level2_raw, level3_raw FROM grantor_spellings"
        ) == [tuple(triple)]
        # The view joins on the raw triple.
        assert _one(
            conn,
            "SELECT count(*) FROM v_grant_rollup WHERE grantor_id IS NULL",
        ) == 0

    def test_a_tab_and_a_space_are_the_same_grantor(self, conn):
        _seed_grants(
            conn,
            [
                ("ESTADO", "MINISTERIO\tDE X", None, None),
                ("ESTADO", "MINISTERIO DE X", None, None),
            ],
        )
        project_grantors(conn)
        assert _one(conn, "SELECT count(*) FROM grantors") == 1
        assert _one(conn, "SELECT count(*) FROM grantor_spellings") == 2


class TestInventeCode:
    def test_it_is_kept_when_all_the_rows_agree(self, conn):
        # 66 of the 421 measured grantors carry one (15.68%).
        _seed_grants(
            conn,
            [("ESTADO", "MINISTERIO DE X", "DG Y", "E00123456")],
            occurrences=4,
        )
        project_grantors(conn)
        assert _one(conn, "SELECT invente_code FROM grantors") == "E00123456"

    def test_a_row_without_code_does_not_erase_the_one_of_its_siblings(self, conn):
        _seed_grants(
            conn,
            [
                ("ESTADO", "MINISTERIO DE X", "DG Y", "E00123456"),
                ("estado", "ministerio de x", "dg y", None),
            ],
        )
        project_grantors(conn)
        assert _one(conn, "SELECT invente_code FROM grantors") == "E00123456"

    def test_a_grantor_with_two_codes_is_written_without_code_and_others_with_theirs(
        self, conn
    ):
        # Measured 0 of 421, so synthetic. Choosing one would publish a link to INVENTE
        # nobody checked.
        _seed_grants(
            conn,
            [
                ("ESTADO", "MINISTERIO DE X", "DG Y", "E00123456"),
                ("estado", "ministerio de x", "dg y", "E00999999"),
                ("LOCAL", "AYUNTAMIENTO DE MACASTRE", "INTERVENCION", "L01000001"),
            ],
        )
        result = project_grantors(conn)
        assert _everything(
            conn,
            "SELECT level1, invente_code FROM grantors ORDER BY level1",
        ) == [("estado", None), ("local", "L01000001")]
        # Both spellings of the conflicting grantor are still there.
        assert _one(
            conn,
            "SELECT count(*) FROM grantor_spellings g "
            "JOIN grantors c ON c.id = g.grantor_id WHERE c.level1 = 'estado'",
        ) == 2
        assert result.inconsistent == (
            ("estado / ministerio de x / dg y", ("E00123456", "E00999999")),
        )
        assert result.inconsistent_share == Share(1, 2, GRANTORS_POPULATION)
        # The share counts the codes written.
        assert result.with_invente_code_share.numerator == 1

    def test_a_grantor_with_a_single_code_is_not_incoherent(self, conn):
        _seed_grants(
            conn,
            [
                ("ESTADO", "MINISTERIO DE X", "DG Y", "E00123456"),
                ("estado", "ministerio de x", "dg y", "E00123456"),
            ],
        )
        result = project_grantors(conn)
        assert result.inconsistent == ()
        assert result.inconsistent_share == Share(0, 1, GRANTORS_POPULATION)
        assert result.with_invente_code_share.numerator == 1


class TestNeverDeletes:
    def test_a_grantor_that_stops_appearing_keeps_its_row_at_zero(self, conn):
        _seed_grants(conn, MEASURED_TRIPLES, occurrences=10)
        project_grantors(conn)
        conn.commit()

        tombstoned = tombstone_where(conn, "grants", "level1 = %s", ("LOCAL",))
        assert tombstoned == 10
        project_grantors(conn)

        row = _one(
            conn,
            "SELECT current_grants FROM grantors WHERE level1 = 'local'",
        )
        assert row == 0
        assert _one(conn, "SELECT count(*) FROM grantors") == len(MEASURED_TRIPLES)

    def test_it_also_keeps_their_spellings(self, conn):
        _seed_grants(conn, MEASURED_TRIPLES, occurrences=10)
        project_grantors(conn)
        conn.commit()
        before = _one(conn, "SELECT count(*) FROM grantor_spellings")

        tombstone_where(conn, "grants", "level1 = %s", ("LOCAL",))
        project_grantors(conn)

        assert _one(conn, "SELECT count(*) FROM grantor_spellings") == before
        occurrences = _one(
            conn,
            "SELECT occurrences FROM grantor_spellings WHERE level1_raw = 'LOCAL'",
        )
        assert occurrences == 0


class TestTheGuards:
    def test_an_empty_projection_is_an_error(self, conn):
        _seed_grants(conn, MEASURED_TRIPLES, occurrences=10)
        project_grantors(conn)
        conn.commit()

        tombstone_where(conn, "grants", "TRUE")
        with pytest.raises(EmptyDimension) as excinfo:
            project_grantors(conn)
        message = str(excinfo.value)
        assert "50" in message
        assert "current grantors" in message
        assert _one(conn, "SELECT sum(current_grants) FROM grantors") == 50

    def test_a_shrinkage_below_the_threshold_is_refused_whole(self, conn):
        _seed_grants(conn, MEASURED_TRIPLES, occurrences=10)
        project_grantors(conn)
        conn.commit()

        # 40 of 50 buried: 20% is left, below the 80% threshold.
        survivors = 50 - tombstone_where(conn, "grants", "level1 <> %s", ("LOCAL",))
        assert survivors == 10

        with pytest.raises(ShrunkDimension) as excinfo:
            project_grantors(conn)
        message = str(excinfo.value)
        assert "10" in message and "50" in message
        assert "current grantors" in message
        assert f"{GRANTORS_SHRINKAGE_THRESHOLD:.0%}" in message
        assert _one(conn, "SELECT sum(current_grants) FROM grantors") == 50

    def test_a_shrinkage_above_the_threshold_is_applied(self, conn):
        _seed_grants(conn, MEASURED_TRIPLES, occurrences=10)
        project_grantors(conn)
        conn.commit()

        # 5 of 50: 90% survives.
        assert tombstone_where(conn, "grants", "level1 = %s AND id %% 1000 <= 5", ("LOCAL",)) == 5
        project_grantors(conn)
        assert _one(conn, "SELECT sum(current_grants) FROM grantors") == 45

    def test_there_is_no_flag_to_skip_the_guard(self):
        # The whole parameter list, since a flag could have any name.
        assert list(inspect.signature(project_grantors).parameters) == ["conn"]


class TestTheLockAndTheTransaction:
    def test_the_projection_takes_a_transaction_lock(self, conn, container_dsn):
        _seed_grants(conn, MEASURED_TRIPLES)
        project_grantors(conn)
        assert not _lock_is_free(conn, container_dsn), "another projection could run"

    def test_the_lock_is_released_on_rollback(self, conn, container_dsn):
        """Positive control: a lock that was never released would be worse than
        none."""
        _seed_grants(conn, MEASURED_TRIPLES)
        project_grantors(conn)
        conn.rollback()
        assert _lock_is_free(conn, container_dsn)

    def test_without_a_caller_transaction_it_does_not_project(self, conn):
        conn.autocommit = True
        with pytest.raises(ValueError) as excinfo:
            project_grantors(conn)
        assert "autocommit" in str(excinfo.value)


class TestTheSurvivor:
    def test_all_grantors_present_but_slumped_is_a_shrinkage(self, conn):
        # All 5 grantors keep a live row but lose 9 in 10.
        _seed_grants(conn, MEASURED_TRIPLES, occurrences=10)
        project_grantors(conn)
        conn.commit()

        tombstoned = tombstone_where(conn, "grants", "id %% 1000 > 1")
        assert tombstoned == 45

        with pytest.raises(ShrunkDimension) as excinfo:
            project_grantors(conn)
        assert "5" in str(excinfo.value) and "50" in str(excinfo.value)
        assert _one(conn, "SELECT sum(current_grants) FROM grantors") == 50


class TestMoneyIsDecimal:
    def test_a_thousand_cents_drag_no_floating_point_error(self, conn):
        # One normalised spelling with 1,000 distinct inner spacings, so SQL's
        # `GROUP BY` does not add them before the Python fold does. In `float` the
        # sum is 9.999999999999831.
        _insert_grants(
            conn,
            [
                _grant_row(
                    k, "ESTADO", "MINISTERIO DE X", f"DG{' ' * k}Y", None,
                    amount=Decimal("0.01"),
                )
                for k in range(1, 1001)
            ],
        )
        project_grantors(conn)
        assert _one(conn, "SELECT count(*) FROM grantors") == 1
        assert _one(
            conn, "SELECT current_aid_equivalent FROM grantors"
        ) == Decimal("10.00")


class TestItIsRecomputable:
    def test_two_consecutive_passes_move_no_id(self, conn):
        _seed_grants(conn, MEASURED_TRIPLES, occurrences=3)
        project_grantors(conn)
        conn.commit()
        before = _everything(conn, "SELECT id, key FROM grantors ORDER BY key")

        project_grantors(conn)
        after = _everything(conn, "SELECT id, key FROM grantors ORDER BY key")
        assert before == after

    def test_the_second_pass_changes_no_tally(self, conn):
        _seed_grants(conn, MEASURED_TRIPLES, occurrences=3)
        project_grantors(conn)
        conn.commit()
        query = (
            "SELECT key, current_grants, current_aid_equivalent, "
            "spellings FROM grantors ORDER BY key"
        )
        before = _everything(conn, query)

        second = project_grantors(conn)
        assert _everything(conn, query) == before
        assert second.grantors_new == 0
        assert second.spellings_new == 0


class TestTheUpsertUpdatesWhatChanged:
    def test_the_second_pass_moves_code_spellings_grants_and_aid(self, conn):
        _seed_grants(
            conn, [("ESTADO", "MINISTERIO DE X", "DG Y", None)], occurrences=20
        )
        _insert_grants(conn, [
            _grant_row(9000, "LOCAL", "AYUNTAMIENTO DE MACASTRE", "INTERVENCION", None)
        ])
        project_grantors(conn)
        conn.commit()

        # An `invente_code` where there was none.
        conn.execute(
            "UPDATE grants SET invente_code = %s "
            "WHERE level1 = 'ESTADO' AND valid_to IS NULL",
            ("E00123456",),
        )
        # A second raw spelling of the same normalised triple.
        _insert_grants(conn, [
            _grant_row(9001, "estado", "ministerio de x", "dg y", "E00123456")
        ])
        # The LOCAL payer is buried whole.
        assert tombstone_where(conn, "grants", "level1 = %s", ("LOCAL",)) == 1

        project_grantors(conn)

        assert _one(
            conn, "SELECT invente_code FROM grantors WHERE level1 = 'estado'"
        ) == "E00123456"
        assert _one(
            conn, "SELECT spellings FROM grantors WHERE level1 = 'estado'"
        ) == 2
        assert _one(
            conn,
            "SELECT current_grants FROM grantors WHERE level1 = 'estado'",
        ) == 21
        assert _one(
            conn,
            "SELECT current_aid_equivalent FROM grantors WHERE level1 = 'estado'",
        ) == Decimal("2100.00")
        assert _one(
            conn,
            "SELECT current_grants FROM grantors WHERE level1 = 'local'",
        ) == 0
        assert _one(
            conn,
            "SELECT current_aid_equivalent FROM grantors WHERE level1 = 'local'",
        ) == Decimal("0")


class TestTheCoverageDenominatorIsIndependent:
    def test_orphan_aggregate_rows_lower_the_share_below_one_hundred_percent(
        self, conn, monkeypatch
    ):
        # If the aggregate lost rows, a denominator from the same query would drop with
        # the numerator and the share would stay at 100%.
        _seed_grants(conn, MEASURED_TRIPLES, occurrences=2)
        original = grantors._l1_aggregate

        def aggregate_without_null_level3(conn):
            return [row for row in original(conn) if row[2] is not None]

        monkeypatch.setattr(grantors, "_l1_aggregate", aggregate_without_null_level3)

        result = project_grantors(conn)
        share = result.coverage_share
        assert share.numerator < share.denominator


class TestTheSharesCarryADenominator:
    def test_every_share_names_its_population(self, conn):
        _seed_grants(conn, MEASURED_TRIPLES, occurrences=2)
        result = project_grantors(conn)

        # The denominator is grantors, not grants.
        code = result.with_invente_code_share
        assert (code.numerator, code.denominator) == (1, 5)
        assert "current grantors" in code.population

        coverage = result.coverage_share
        assert (coverage.numerator, coverage.denominator) == (10, 10)
        assert "current grants" in coverage.population

        several = result.with_several_spellings_share
        assert (several.numerator, several.denominator) == (0, 5)
        assert "current grantors" in several.population
