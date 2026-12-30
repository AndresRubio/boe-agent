"""The reconciliation against `grandesbeneficiarios`, and above all its coverage: it
must never report "all match" over the entities it managed to cross.

| population | falsifies |
|---|---|
| `large_beneficiaries_2026-09-13.json`, 18 real rows | the four states at once |
| `grants_nif_U02560001.json`, a UTE in full | matching to the cent |
| `grants_nif_Q2866001G.json`, 1,925 of 5,867 | a discrepancy with no data touched |
| rows made up here | the no-NIF cases, where natural persons live, never committed |
"""

from decimal import Decimal
from pathlib import Path

import pytest

from boe_agent.commands.reconcile import (
    MATCHES,
    DISAGREES,
    NO_KEY,
    NO_COUNTERPART,
    Cell,
    InconsistentCell,
    EmptyPopulation,
    ReconciliationResult,
    reconcile,
    population_name,
)
from boe_agent.db.yearly_totals import (
    WithheldCell,
    QuarantineRetention,
    L1Totals,
    L1Total,
    withheld_population_name,
    quarantine_retention,
    l1_totals,
)
from boe_agent.domain.commitments import COMMITMENTS_LABEL
from boe_agent.domain.share import Share

from tests.support.grants import F_RED_CROSS, F_UTE, load, grants_of, seed
from tests.support.connections import UnclosableConnection
from tests.support.retention import quarantine_position, l0_record, seed_l0

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

F_GB = "large_beneficiaries_2026-09-13.json"
#: The four entities of the aggregate file by the part they play, written here too so
#: that editing the file's header cannot keep these tests green.
NIF_MATCHES = "U02560001"
NIF_DIFFERS = "Q2866001G"
NIF_WITHOUT_L1 = ("A85309219", "Q2818002D")
GB_ROWS = 18


# ------------------------------------------------ made-up rows


def _row(nif_or_token, fiscal_year, amount, person_id):
    """A row of the aggregate in the source's shape."""
    return {
        "idPersona": person_id,
        "ejercicio": fiscal_year,
        "beneficiario": f"{nif_or_token} MADE UP ENTITY {person_id}",
        "ayudaETotal": amount,
    }


def _totals(by_nif=None, by_id=None, fiscal_year=2025) -> L1Totals:
    return L1Totals(
        fiscal_year=fiscal_year,
        by_nif={
            k: v if isinstance(v, L1Total) else L1Total(Decimal(v), 1, ())
            for k, v in (by_nif or {}).items()
        },
        by_person_id={
            k: v if isinstance(v, L1Total) else L1Total(Decimal(v), 1, ())
            for k, v in (by_id or {}).items()
        },
    )


def _retention(retained=(), fiscal_year=2025) -> QuarantineRetention:
    """Our own quarantine of the year, as rows. An empty one is a measured state, not a
    default, so every test must pass one.
    """
    return QuarantineRetention(
        fiscal_year=fiscal_year,
        cells=tuple(
            WithheldCell(
                day_window=f"{fiscal_year}-11-03",
                invariant="value_out_of_range",
                nif=nif,
                person_id=person_id,
                aid_equivalent=None if amount is None else Decimal(amount),
            )
            for nif, person_id, amount in retained
        ),
    )


class TestFourStates:
    """Every row falls in exactly one state, derived from the cell's content."""

    def test_a_row_that_matches_to_the_cent(self):
        rows = [_row("G11111111", 2025, 1000.55, 700001)]
        r = reconcile(rows, fiscal_year=2025, totals=_totals({"G11111111": "1000.55"}), retention=_retention())
        assert [c.state for c in r.cells] == [MATCHES]
        assert r.cells[0].difference == Decimal(0)

    def test_one_cent_of_difference_is_already_a_discrepancy(self):
        """To the cent: the two cells that failed did so by 1,415 € on 154 M and by
        264,464.91 € on 762 M, and a tolerance would have hidden them.
        """
        rows = [_row("G11111111", 2025, 1000.55, 700001)]
        r = reconcile(rows, fiscal_year=2025, totals=_totals({"G11111111": "1000.56"}), retention=_retention())
        assert [c.state for c in r.cells] == [DISAGREES]
        assert r.cells[0].difference == Decimal("-0.01")

    def test_no_counterpart_in_l1_is_not_a_zero_discrepancy(self):
        """L1 has nothing of the entity: not a discrepancy of the whole amount but "could not
        compare".
        """
        rows = [_row("G11111111", 2025, 1000.55, 700001)]
        r = reconcile(rows, fiscal_year=2025, totals=_totals(), retention=_retention())
        assert [c.state for c in r.cells] == [NO_COUNTERPART]
        assert r.cells[0].l1 is None
        assert r.cells[0].difference is None
        assert r.discrepancies == ()

    def test_a_real_zero_in_l1_is_a_discrepancy(self):
        """The control: zero in L1 against a thousand at the source is a discrepancy."""
        rows = [_row("G11111111", 2025, 1000.55, 700001)]
        r = reconcile(rows, fiscal_year=2025, totals=_totals({"G11111111": "0"}), retention=_retention())
        assert [c.state for c in r.cells] == [DISAGREES]
        assert r.cells[0].l1 == Decimal(0)

    def test_a_row_without_nif_is_rescued_by_person_id(self):
        """The made-up identifier has the most frequent shape of the no-NIF rows (12 digits,
        162 of 269) and is nobody's.
        """
        rows = [_row("900000011001", 2025, 500.0, 700002)]
        r = reconcile(rows, fiscal_year=2025, totals=_totals(by_id={700002: "500.00"}), retention=_retention())
        assert [c.state for c in r.cells] == [MATCHES]
        assert r.cells[0].key == "person_id"
        assert r.cells[0].nif is None

    def test_a_row_without_nif_or_person_id_has_no_key_at_all(self):
        rows = [{"beneficiario": "ZZ99 MADE UP ENTITY", "ejercicio": 2025,
                 "ayudaETotal": 7.0}]
        r = reconcile(rows, fiscal_year=2025, totals=_totals(), retention=_retention())
        assert [c.state for c in r.cells] == [NO_KEY]
        assert r.cells[0].key is None

    def test_the_nif_rules_and_the_person_id_does_not_retry(self):
        """A row with a NIF that L1 does not know has no counterpart even if its `idPersona`
        is in L1.
        """
        rows = [_row("G11111111", 2025, 1000.0, 700003)]
        r = reconcile(
            rows, fiscal_year=2025, totals=_totals(by_id={700003: "1000.00"}),
            retention=_retention(),
        )
        assert [c.state for c in r.cells] == [NO_COUNTERPART]
        assert r.cells[0].key == "nif"

    def test_the_four_states_are_a_partition(self):
        """Without this a new branch of `state` could leave rows outside every bucket."""
        rows = [
            _row("G11111111", 2025, 100.0, 700001),  # matches
            _row("A22222222", 2025, 100.0, 700002),  # disagrees
            _row("P33333333", 2025, 100.0, 700003),  # no counterpart
            _row("900000011001", 2025, 100.0, 700004),  # no counterpart (idPersona)
            {"beneficiario": "ZZ ENTITY", "ejercicio": 2025, "ayudaETotal": 100.0},
        ]
        r = reconcile(
            rows,
            fiscal_year=2025,
            totals=_totals({"G11111111": "100.00", "A22222222": "99.00"}),
            retention=_retention(),
        )
        buckets = (r.matching, r.discrepancies, r.without_counterpart, r.without_key)
        assert sum(len(c) for c in buckets) == r.rows == 5
        ids = [id(c) for bucket in buckets for c in bucket]
        assert len(ids) == len(set(ids))


class TestCoverageStaysWithTheResult:
    """No "reconciles" without saying over which share of which population."""

    def test_the_denominator_of_every_share_is_the_whole_population(self):
        """One row matches and four cannot be compared: 1 of 5, not 1 of 1."""
        rows = [
            _row("G11111111", 2025, 100.0, 700001),
            _row("A22222222", 2025, 100.0, 700002),
            _row("P33333333", 2025, 100.0, 700003),
            _row("B44444444", 2025, 100.0, 700004),
            _row("Q55555555", 2025, 100.0, 700005),
        ]
        r = reconcile(rows, fiscal_year=2025, totals=_totals({"G11111111": "100.00"}), retention=_retention())

        assert r.rows == 5
        assert r.reconciled_share == Share(1, 5, population_name(2025))
        assert r.reconciled_share.percentage == pytest.approx(20.0)
        assert r.covered_share == Share(1, 5, population_name(2025))
        assert r.reconciled_money_share.denominator == Decimal("500.0")
        assert r.covered_money_share.denominator == Decimal("500.0")

    def test_on_an_empty_l1_it_says_zero_coverage_of_the_whole_population(self):
        """Against an empty L1 there are zero discrepancies, which looks like all is well. The
        coverage of 0 of 5 and the five rows without counterpart tell it apart.
        """
        rows = [_row(f"G1111111{i}", 2025, 100.0, 700000 + i) for i in range(5)]
        r = reconcile(rows, fiscal_year=2025, totals=_totals(), retention=_retention())

        assert r.discrepancies == ()
        assert r.rows == 5
        assert len(r.without_counterpart) == 5
        assert r.covered_share == Share(0, 5, population_name(2025))
        assert r.covered_share.percentage == 0.0
        assert r.reconciled_share.percentage == 0.0
        assert r.covered_money_share == Share(
            Decimal(0), Decimal("500.0"), population_name(2025)
        )

    def test_the_report_names_the_population_denominator_and_the_uncovered(self):
        """Population, denominator and coverage in the same text."""
        rows = [_row(f"G1111111{i}", 2025, 100.0, 700000 + i) for i in range(5)]
        report = reconcile(rows, fiscal_year=2025, totals=_totals(), retention=_retention()).report()

        assert population_name(2025) in report
        assert "0 of 5" in report
        assert "aid_equivalent" in report
        assert "NO COUNTERPART" in report.upper()

    def test_the_report_ends_with_the_commitments_tag(self):
        """Reconciled money is committed money."""
        rows = [_row(f"G1111111{i}", 2025, 100.0, 700000 + i) for i in range(5)]
        report = reconcile(rows, fiscal_year=2025, totals=_totals(), retention=_retention()).report()

        assert report.splitlines()[-1] == COMMITMENTS_LABEL
        assert report.count(COMMITMENTS_LABEL) == 1

    def test_there_is_no_stored_count_to_trust(self):
        """No count can be stored apart from its population: one cell per row. `retention` is
        a second census, not a count.
        """
        assert ReconciliationResult._fields == (
            "population",
            "fiscal_year",
            "cells",
            "retention",
        )
        assert QuarantineRetention._fields == ("fiscal_year", "cells")

    def test_the_extractable_nif_share_publishes_the_bucket_that_does_not_join(self):
        """269 rows of 2025 with no NIF carry 387,541,216.28 €. In small: 2 of 5 rows and
        350 of 500 €.
        """
        rows = [
            _row("G11111111", 2025, 100.0, 700001),
            _row("A22222222", 2025, 50.0, 700002),
            _row("P33333333", 2025, 100.0, 700003),
            _row("900000011001", 2025, 200.0, 700004),
            _row("ZZ99", 2025, 50.0, 700005),
        ]
        r = reconcile(rows, fiscal_year=2025, totals=_totals(), retention=_retention())
        assert r.with_extractable_nif_share == Share(3, 5, population_name(2025))
        assert r.money_with_extractable_nif_share == Share(
            Decimal("250.0"), Decimal("500.0"), population_name(2025)
        )
        assert r.crossed_by_person_id_share.numerator == 2

    def test_an_empty_population_is_not_a_reconciliation_with_zero_coverage(self):
        """With no row of the year every share would be `None`: the reconciliation was not
        done.
        """
        with pytest.raises(EmptyPopulation):
            reconcile(
                [_row("G11111111", 2024, 100.0, 700001)],
                fiscal_year=2025,
                totals=_totals(),
                retention=_retention(),
            )

    def test_rows_from_other_years_do_not_enter_the_denominator(self):
        """The API drops `fiscal_year`, so the split happens here, or 2025 would be measured
        against 148,916 rows instead of 32,934.
        """
        rows = [
            _row("G11111111", 2025, 100.0, 700001),
            _row("A22222222", 2024, 100.0, 700002),
            _row("P33333333", 2026, 100.0, 700003),
        ]
        r = reconcile(rows, fiscal_year=2025, totals=_totals(), retention=_retention())
        assert r.rows == 1
        assert r.fiscal_year == 2025
        assert all(c.fiscal_year == 2025 for c in r.cells)


class TestPersonIdConsistency:
    """The two endpoints are not measured to share `idPersona`, so a share checks it on
    every run.
    """

    def test_when_they_agree_the_share_is_a_hundred_percent(self):
        rows = [_row("G11111111", 2025, 100.0, 700001)]
        totals = L1Totals(
            fiscal_year=2025,
            by_nif={"G11111111": L1Total(Decimal("100.00"), 3, (700001,))},
            by_person_id={},
        )
        r = reconcile(rows, fiscal_year=2025, totals=totals, retention=_retention())
        assert r.person_id_coherence_share == Share(
            1, 1, f"rows of {population_name(2025)} crossed by NIF with a counterpart"
        )

    def test_when_they_disagree_the_share_says_so(self):
        """A low share would mean the `idPersona` rescue crosses different namespaces."""
        rows = [_row("G11111111", 2025, 100.0, 700001)]
        totals = L1Totals(
            fiscal_year=2025,
            by_nif={"G11111111": L1Total(Decimal("100.00"), 3, (999999,))},
            by_person_id={},
        )
        r = reconcile(rows, fiscal_year=2025, totals=totals, retention=_retention())
        assert r.person_id_coherence_share.numerator == 0
        assert r.person_id_coherence_share.denominator == 1

    def test_with_no_rows_to_check_it_says_nothing(self):
        rows = [_row("G11111111", 2025, 100.0, 700001)]
        r = reconcile(rows, fiscal_year=2025, totals=_totals(), retention=_retention())
        assert r.person_id_coherence_share.denominator == 0
        assert r.person_id_coherence_share.percentage is None


class TestNoDiscrepancyWithoutSeparatingOwnQuarantine:
    """Records our own constraints reject make an entity disagree, and without this the
    report would blame BDNS. On the largest day of 2025 that was 150 rows, 3.264 % of
    its organisations, 195,964.71 € of 115,056,660.20 €.
    """

    def test_you_cannot_reconcile_without_saying_what_is_in_our_quarantine(self):
        """An empty retention is an answer; leaving it out is not."""
        rows = [_row("G11111111", 2025, 1000.55, 700001)]
        with pytest.raises(TypeError):
            reconcile(rows, fiscal_year=2025, totals=_totals())

    def test_a_discrepancy_says_how_much_of_it_is_our_quarantine(self):
        """The three figures differ on purpose, so a string cannot match by coincidence."""
        rows = [_row("G11111111", 2025, 1000.55, 700001)]
        r = reconcile(
            rows,
            fiscal_year=2025,
            totals=_totals({"G11111111": "800.55"}),
            retention=_retention([("G11111111", 700001, "120.00")]),
        )
        (cell,) = r.cells
        assert cell.state == DISAGREES
        assert cell.difference == Decimal("200.00")
        assert cell.withheld == Decimal("120.00")
        assert cell.unretained_difference == Decimal("80.00")

        line = _the_line_of(r.report(), "G11111111")
        assert "200.00" in line and "120.00" in line and "80.00" in line

    def test_an_entity_L1_lacks_because_we_quarantined_it_says_so(self):
        """If every row of an entity was quarantined it has no counterpart, which would read
        as never fetched.
        """
        rows = [_row("G11111111", 2025, 1000.55, 700001)]
        r = reconcile(
            rows,
            fiscal_year=2025,
            totals=_totals(),
            retention=_retention([("G11111111", 700001, "1000.55")]),
        )
        (cell,) = r.cells
        assert cell.state == NO_COUNTERPART
        assert cell.difference is None
        assert cell.withheld == Decimal("1000.55")
        assert cell.unretained_difference is None
        assert "1000.55" in _the_line_of(r.report(), "G11111111")

    def test_without_a_joinable_key_no_retention_can_be_attributed(self):
        """Zero withheld is a measurement; "no key to attribute with" is something else."""
        rows = [{"beneficiario": "ZZ ENTITY", "ejercicio": 2025, "ayudaETotal": 10.0}]
        r = reconcile(
            rows,
            fiscal_year=2025,
            totals=_totals(),
            retention=_retention([("G11111111", 700001, "50.00")]),
        )
        (cell,) = r.cells
        assert cell.state == NO_KEY
        assert cell.withheld is None

    def test_a_cell_without_a_key_and_with_retention_is_inconsistent(self):
        with pytest.raises(InconsistentCell):
            Cell(
                nif=None,
                person_id=None,
                fiscal_year=2025,
                source=Decimal("10"),
                l1=None,
                key=None,
                person_id_in_l1=None,
                withheld=Decimal("1"),
            )

    def test_a_cell_with_a_key_and_no_measured_retention_is_inconsistent(self):
        """`withheld=None` beside a key would make retention optional again."""
        with pytest.raises(InconsistentCell):
            Cell(
                nif="G11111111",
                person_id=700001,
                fiscal_year=2025,
                source=Decimal("10"),
                l1=None,
                key="nif",
                person_id_in_l1=None,
                withheld=None,
            )

    def test_the_quarantine_share_is_not_normalised_over_what_joined(self):
        """The denominator is the whole population, not the one row that crossed."""
        rows = [
            _row("G11111111", 2025, 100.0, 700001),  # disagrees, with retention
            _row("A22222222", 2025, 100.0, 700002),  # no counterpart
            _row("P33333333", 2025, 100.0, 700003),  # no counterpart
            _row("Q44444444", 2025, 100.0, 700004),  # no counterpart
        ]
        r = reconcile(
            rows,
            fiscal_year=2025,
            totals=_totals({"G11111111": "40.00"}),
            retention=_retention([("G11111111", 700001, "60.00")]),
        )
        assert len(r.discrepancies) == 1
        share = r.discrepancies_with_retention_share
        assert share.numerator == 1
        assert share.denominator == r.rows == 4, (
            "normalised over the discrepancies it would say 1 of 1 and publish "
            "a 100 % that means nothing"
        )
        assert share.population == population_name(2025)

    def test_retained_money_is_published_over_the_source_money(self):
        rows = [_row("G11111111", 2025, 400.0, 700001)]
        r = reconcile(
            rows,
            fiscal_year=2025,
            totals=_totals({"G11111111": "300.00"}),
            retention=_retention([("G11111111", 700001, "100.00")]),
        )
        share = r.withheld_money_share
        assert share.numerator == Decimal("100.00")
        assert share.denominator == r.source_money == Decimal("400.0")

    def test_the_report_says_out_loud_that_the_cause_may_be_ours(self):
        """It comes before the cell detail, so it is read before any figure that could blame
        the source.
        """
        report = _empty_report().splitlines()
        header = [i for i, l in enumerate(report) if "OUR QUARANTINE" in l]
        assert len(header) == 1, report
        assert "because of us, not of BDNS" in report[header[0]]
        detail = [i for i, l in enumerate(report) if l.startswith("    ")]
        assert all(i > header[0] for i in detail), report

    def test_read_only_mode_requires_the_three_tables_it_reads(self):
        """The three tables that are really read, checked rather than created."""
        from boe_agent.commands import reconcile as module

        assert module.REQUIRED_TABLES == ("grants", "quarantine", "l0_pages")
        source = (
            Path(__file__).resolve().parents[2]
            / "src/boe_agent/commands/reconcile.py"
        ).read_text(encoding="utf-8")
        assert "require_tables(conn, REQUIRED_TABLES)" in source

    def test_the_retention_year_must_be_the_one_being_reconciled(self):
        """Subtracting 2024's quarantine from 2025 would invent explanations."""
        rows = [_row("G11111111", 2025, 100.0, 700001)]
        with pytest.raises(ValueError) as excinfo:
            reconcile(
                rows,
                fiscal_year=2025,
                totals=_totals(),
                retention=_retention(fiscal_year=2024),
            )
        assert "2024" in str(excinfo.value)


class TestRetentionPublishesItsOwnPopulation:
    """`QuarantineRetention` keeps one cell per row and stores no count either."""

    def test_shares_go_against_quarantine_rows_not_against_readable_ones(self):
        retention = _retention(
            [
                ("G11111111", 700001, "10.00"),  # attributable
                (None, 700002, "20.00"),  # attributable by idPersona
                ("A22222222", 700003, None),  # no readable amount
                (None, None, None),  # neither key nor amount
            ]
        )
        assert retention.rows == 4
        assert retention.money == Decimal("30.00")
        assert retention.with_readable_amount_share == Share(
            2, 4, withheld_population_name(2025)
        )
        assert retention.attributable_share == Share(
            2, 4, withheld_population_name(2025)
        )

    def test_with_no_quarantine_rows_the_shares_say_no_denominator(self):
        """"We withhold nothing" must differ from "nobody looked"."""
        retention = _retention()
        assert retention.rows == 0
        assert retention.attributable_share.percentage is None
        report = _empty_report()
        assert "0 rows over 0 days" in report
        assert "0 of 0 (no denominator)" in report

    def test_the_nif_rules_and_the_person_id_only_rescues_here_too(self):
        """The same rule as `_resolve`."""
        retention = _retention([("G11111111", 700001, "10.00")])
        assert retention.by_nif == {"G11111111": Decimal("10.00")}
        assert retention.by_person_id == {700001: Decimal("10.00")}
        # A cell crossed by `idPersona` does not see another entity's retention by NIF.
        assert retention.withheld_from(nif=None, person_id=999999) == Decimal(0)


def _the_line_of(report: str, needle: str) -> str:
    lines = [l for l in report.splitlines() if needle in l]
    assert len(lines) == 1, (needle, report)
    return lines[0]


def _empty_report() -> str:
    return reconcile(
        [_row("G11111111", 2025, 100.0, 700001)],
        fiscal_year=2025,
        totals=_totals(),
        retention=_retention(),
    ).report()


class TestNamesAreNeverMatched:
    def test_the_module_imports_nothing_that_matches_text(self):
        """`difflib` here would mean matching by name had come in."""
        source = (
            Path(__file__).resolve().parents[2]
            / "src/boe_agent/commands/reconcile.py"
        ).read_text(encoding="utf-8")
        for forbidden in ("difflib", "SequenceMatcher", "levenshtein", "ILIKE"):
            assert forbidden not in source


class TestGuardOnTheNewFixture:
    """`ALL_OF_THEM` is a fixed list, so the new fixture is passed to the guard here."""

    def test_the_three_cuts_point_at_no_row(self):
        from tests.fixtures import natural_person_guard

        assert natural_person_guard.review(load(F_GB)["registros"]) == []

    def test_the_fixture_declares_what_it_brings(self):
        doc = load(F_GB)
        assert len(doc["registros"]) == GB_ROWS
        assert doc["registros_verbatim"] == GB_ROWS
        assert doc["registros_sinteticos"] == 0
        assert sum(e["filas"] for e in doc["entidades"]) == GB_ROWS
        declared = {e["nif"] for e in doc["entidades"]}
        assert declared == {NIF_MATCHES, NIF_DIFFERS, *NIF_WITHOUT_L1}
        # Every row carries its NIF first: proof that `nifCif` filtered when captured.
        assert {r["beneficiario"].split()[0] for r in doc["registros"]} == declared
        # And the script that rebuilds it exists where it says.
        assert (FIXTURES.parent.parent / doc["reconstruible_con"]).resolve().exists()


@pytest.fixture
def db(migrated_connection):
    return migrated_connection


@pytest.mark.db
class TestYearReportDoesNotBlameBdnsForWhatIsOurs:
    """End to end on Postgres: part of an entity's records are in `quarantine`, and the
    report says how much of the discrepancy is ours.
    """

    def test_the_discrepancy_is_published_with_its_retained_part(self, db):
        seed(db, grants_of(F_RED_CROSS))
        seed_l0(
            db,
            [l0_record(f"{NIF_DIFFERS} MADE UP ENTITY *", 1234.56, 700009)],
        )
        quarantine_position(db, position=0)
        totals = l1_totals(db, fiscal_year=2025)
        retention = quarantine_retention(db, fiscal_year=2025)
        r = reconcile(
            load(F_GB)["registros"],
            fiscal_year=2025,
            totals=totals,
            retention=retention,
        )
        cell = next(c for c in r.cells if c.nif == NIF_DIFFERS)
        assert cell.state == DISAGREES
        assert cell.withheld == Decimal("1234.56")
        assert cell.unretained_difference == cell.difference - Decimal("1234.56")
        report = r.report()
        assert "1234.56" in _the_line_of(report, NIF_DIFFERS)
        assert r.discrepancies_with_retention_share.numerator == 1
        assert r.discrepancies_with_retention_share.denominator == r.rows

    def test_the_production_path_reads_the_quarantine_unasked(self, db):
        """`reconcile` demands the retention, but the production path must fetch it. The
        injected `transport` keeps the client off the network.
        """
        import httpx

        from boe_agent.commands.reconcile import reconcile_fiscal_year
        from boe_agent.network.client import Client

        seed(db, grants_of(F_RED_CROSS))
        seed_l0(
            db,
            [l0_record(f"{NIF_DIFFERS} MADE UP ENTITY *", 1234.56, 700009)],
        )
        quarantine_position(db, position=0)
        rows = load(F_GB)["registros"]
        envelope = {
            "advertencia": "x",
            "totalElements": len(rows),
            "content": rows,
        }

        def handler(request):
            return httpx.Response(200, json=envelope)

        with Client(transport=httpx.MockTransport(handler), retries=1) as client:
            assert client.pause == 0.0
            r = reconcile_fiscal_year(db, client, fiscal_year=2025, page_size=10000)
        assert r.retention.rows == 1
        cell = next(c for c in r.cells if c.nif == NIF_DIFFERS)
        assert cell.withheld == Decimal("1234.56")

    def test_the_report_publishes_the_discrepancies_and_nobody_else_does(
        self, db, monkeypatch, capsys
    ):
        """`_main` writes the report and nothing else, so no discrepancy can come out without
        what is withheld beside it. `connect_db` and `Client` are imported inside `_main`,
        so they are patched at their source.
        """
        import sys

        import httpx

        from boe_agent.commands import reconcile
        from boe_agent.db import connection as connection_module
        from boe_agent.network import client as client_module

        seed(db, grants_of(F_RED_CROSS))
        seed_l0(
            db,
            [l0_record(f"{NIF_DIFFERS} MADE UP ENTITY *", 1234.56, 700009)],
        )
        quarantine_position(db, position=0)
        db.commit()  # `_main` rolls its transaction back when it ends
        rows = load(F_GB)["registros"]
        envelope = {"advertencia": "x", "totalElements": len(rows), "content": rows}
        client_class = client_module.Client

        def client(**_options):
            return client_class(
                transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=envelope)),
                retries=1,
            )

        monkeypatch.setattr(
            connection_module, "connect_db", lambda *_a, **_k: UnclosableConnection(db)
        )
        monkeypatch.setattr(client_module, "Client", client)
        monkeypatch.setattr(sys, "argv", ["reconciliation", "2025"])

        with pytest.raises(SystemExit) as excinfo:
            reconcile._main()
        printed = capsys.readouterr()

        with client() as c:
            expected = reconcile.reconcile_fiscal_year(db, c, fiscal_year=2025)
        assert expected.discrepancies, "with no discrepancies there would be nothing to watch"
        assert printed.out == expected.report() + "\n"
        assert "1234.56" in _the_line_of(printed.out, NIF_DIFFERS)
        assert printed.err == ""
        assert excinfo.value.code == 1


@pytest.mark.db
class TestEndToEnd:
    """The real aggregate against a real L1, all four states at once."""

    def test_the_states_come_from_the_data_and_not_from_a_label(self, db):
        seed(db, grants_of(F_UTE) + grants_of(F_RED_CROSS))
        totals = l1_totals(db, fiscal_year=2025)
        r = reconcile(load(F_GB)["registros"], fiscal_year=2025, totals=totals, retention=_retention())

        by_nif = {c.nif: c for c in r.cells}
        assert r.rows == 4, "one 2025 row for each of the four entities"
        assert by_nif[NIF_MATCHES].state == MATCHES
        assert by_nif[NIF_DIFFERS].state == DISAGREES
        for nif in NIF_WITHOUT_L1:
            assert by_nif[nif].state == NO_COUNTERPART

        assert r.reconciled_share == Share(1, 4, population_name(2025))
        assert r.covered_share == Share(2, 4, population_name(2025))

    def test_the_ute_matches_to_the_cent_in_the_four_years_it_shares(self, db):
        """Four (entity, year) cells match to the cent. 2026 is left out: the source publishes
        no row although L1 holds 38,044.91 €, the direction this does not measure.
        """
        seed(db, grants_of(F_UTE))
        rows = load(F_GB)["registros"]
        matched = 0
        for fiscal_year in (2022, 2023, 2024, 2025):
            totals = l1_totals(db, fiscal_year=fiscal_year)
            r = reconcile(
                rows,
                fiscal_year=fiscal_year,
                totals=totals,
                retention=_retention(fiscal_year=fiscal_year),
            )
            cell = next(c for c in r.cells if c.nif == NIF_MATCHES)
            assert cell.state == MATCHES, (fiscal_year, cell)
            assert cell.difference == Decimal(0)
            matched += 1
        assert matched == 4

    def test_with_empty_l1_coverage_is_zero_and_there_are_no_discrepancies(self, db):
        """Zero discrepancies and coverage 0 of 4, each read on its own line, and every share
        taken from the type divides by the whole population.
        """
        totals = l1_totals(db, fiscal_year=2025)
        r = reconcile(load(F_GB)["registros"], fiscal_year=2025, totals=totals, retention=_retention())
        assert r.discrepancies == ()
        assert r.covered_share == Share(0, 4, population_name(2025))
        assert r.reconciled_share.percentage == 0.0
        assert len(r.without_counterpart) == 4
        report = r.report()
        assert _the_line_of(report, "disagree:").strip().endswith("0 of 4")
        assert "0 of 4 (0.000 %)" in _the_line_of(report, "COVERAGE")
        integers = {r.rows, r.source_money}
        shares = [n for n in dir(type(r)) if n.endswith("_share")]
        assert shares
        for name in shares:
            share = getattr(r, name)
            if share.denominator == 0:
                assert share.percentage is None, name
            else:
                assert share.denominator in integers, (name, share)
