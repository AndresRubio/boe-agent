"""The quarantine limits: the empty taxonomy, the window threshold and the range share,
alone and on real populations.
"""

import itertools
from datetime import date, timedelta

import pytest

from boe_agent.commands import project
from boe_agent.commands.project import project_range, project_window
from boe_agent.db import versioned_grants, quarantine, redacted_pages
from boe_agent.sources import bdns
from boe_agent.parsing.grants import EmptyInstrumentTaxonomy

from tests.support.grants import load
from tests.support.connections import open_without_lock
from tests.support.day_in_l0 import (
    GRANT_INSTRUMENT_ID,
    DAY_WINDOW,
    load_fixture_into_l0,
    load_instrument_taxonomy,
    last_sequence_value,
)
from tests.support.window_plan import JANUARY, NEW_YEARS_EVE, printed_report, window_plan


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


#: The "GARANTÍA" id in `instruments.json`. Without it and `GRANT_INSTRUMENT_ID` the
#: taxonomy has rows but none that matches the day, so the whole window is quarantined.
GUARANTEE_INSTRUMENT_ID = 4


@pytest.mark.db
class TestEmptyInstrumentTaxonomy:
    """Projecting against an empty instrument taxonomy must be impossible: on an empty
    table no other guard fires, and the run would exit 0 with a day in quarantine.
    """

    def test_projecting_a_window_without_the_taxonomy_loaded_aborts(self, conn):
        load_fixture_into_l0(conn)
        # The taxonomy is not loaded: the operating mistake the guard names.

        with pytest.raises(EmptyInstrumentTaxonomy) as excinfo:
            project_window(conn, day_window=DAY_WINDOW)

        message = str(excinfo.value)
        assert "instruments" in message
        # The message says the fix, not only the symptom.
        assert "taxonomies" in message

    def test_not_a_single_record_is_quarantined_before_aborting(self, conn):
        """It aborts before the first record, so no row is written anywhere."""
        load_fixture_into_l0(conn)

        with pytest.raises(EmptyInstrumentTaxonomy):
            project_window(conn, day_window=DAY_WINDOW)

        assert quarantine.quarantine_pending(conn, day_window=DAY_WINDOW) == []
        assert versioned_grants.current_rows(conn, day_window=DAY_WINDOW) == []
        assert last_sequence_value(conn) == 1


class TestQuarantineThresholdIsDerived:
    """The threshold and its edges, with no database, at 291 and at the two largest days.
    At 291 alone, 0.9954 would behave exactly like 0.995.
    """

    def test_zero_from_empty_is_not_judged_and_zero_from_broken_is(self):
        """A window that brought nothing is not this guard's business; one that brought one
        and wrote none is.
        """
        project._verify_quarantine_rate(day_window=DAY_WINDOW, records_read=0, quarantined=0)
        with pytest.raises(project.ExcessiveQuarantine):
            project._verify_quarantine_rate(day_window=DAY_WINDOW, records_read=1, quarantined=1)

    @pytest.mark.parametrize(
        ("records_read", "ceiling", "one_more"),
        [(291, 289, 290), (4291, 4269, 4270), (4596, 4573, 4574)],
    )
    def test_the_ceiling_is_in_rows_not_only_in_percent(self, records_read, ceiling, one_more):
        """`(records_read, passes_up_to, rejects_from)`, with `⌊0.995·n⌋` worked by hand:
        derived from the guard's formula it would check nothing. 289 of 291 is committed
        on purpose, and a window of 4,596 can lose 4,573 rows.
        """
        project._verify_quarantine_rate(
            day_window=DAY_WINDOW, records_read=records_read, quarantined=ceiling
        )
        with pytest.raises(project.ExcessiveQuarantine):
            project._verify_quarantine_rate(
                day_window=DAY_WINDOW, records_read=records_read, quarantined=one_more
            )

    @pytest.mark.parametrize(("records_read", "quarantined"), [(291, 291), (4596, 4574)])
    def test_the_message_carries_denominator_and_population_name(self, records_read, quarantined):
        with pytest.raises(project.ExcessiveQuarantine) as excinfo:
            project._verify_quarantine_rate(
                day_window=DAY_WINDOW, records_read=records_read, quarantined=quarantined
            )

        message = str(excinfo.value)
        assert str(records_read) in message
        assert str(quarantined) in message
        assert project.QUARANTINE_POPULATION in message
        assert "99.5" in message


@pytest.mark.db
class TestQuarantineRateOverTheWindow:
    """The same guard through the projection, with the fixture's 291 organisations against
    a taxonomy where nothing matches.
    """

    def test_not_one_row_of_the_291_quarantines_stays_written(self, conn):
        """The guard fires with the 291 rows already inserted: none may remain."""
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(
            conn,
            exclude_ids=frozenset({GRANT_INSTRUMENT_ID, GUARANTEE_INSTRUMENT_ID}),
        )

        with pytest.raises(project.ExcessiveQuarantine):
            project_window(conn, day_window=DAY_WINDOW)

        assert quarantine.quarantine_pending(conn, day_window=DAY_WINDOW) == []
        assert versioned_grants.current_rows(conn, day_window=DAY_WINDOW) == []

    def test_the_window_counts_as_failure_and_the_sweep_goes_on(self, conn):
        """A high rate can be one day's, so it is recorded and the range goes on, but the run
        does not come out clean.
        """
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(
            conn,
            exclude_ids=frozenset({GRANT_INSTRUMENT_ID, GUARANTEE_INSTRUMENT_ID}),
        )

        summary = project_range(conn, date(2026, 9, 3), date(2026, 9, 4))

        assert summary["failures"] == 1
        assert summary["windows_with_failure"] == [DAY_WINDOW]
        assert summary["day_windows"] == 1  # 2026-09-04, which L0 does not hold
        assert list(summary["failure_reasons"]) == [DAY_WINDOW]
        assert summary["failure_reasons"][DAY_WINDOW].startswith("ExcessiveQuarantine: ")


#: The five quarantine rates measured on real data, `(day_window, records_read,
#: quarantined)`, behind `RANGE_QUARANTINE_THRESHOLD` (docs/measurements.md).
MEASURED_QUARANTINE = (
    ("2026-09-03", 291, 0),
    ("2025-01-01", 1585, 0),
    ("2025-06-30", 5186, 0),
    ("2025-11-03", 4596, 150),
    ("2025-12-01", 4291, 0),
)

#: 150 of 15,949 = 0.9405 %, the only range rate ever measured here.
MEASURED_READ = sum(records_read for _, records_read, _ in MEASURED_QUARANTINE)
MEASURED_QUARANTINED = sum(c for _, _, c in MEASURED_QUARANTINE)


def _verify_range(
    *,
    records_read,
    quarantined,
    projected=("2025-01-01", "2025-01-02"),
    not_attempted=(),
    with_failure=(),
):
    """The pure guard with two windows by default, the other floor."""
    project._verify_range_quarantine_share(
        records_read=records_read,
        quarantined=quarantined,
        projected=tuple(projected),
        not_attempted=tuple(not_attempted),
        with_failure=tuple(with_failure),
    )


class TestRangeQuarantineShareIsDerived:
    """The range share covers what the window guard cannot: 365 days at 99 % pass one by
    one.
    """

    def test_the_whole_measured_population_passes_in_any_order(self):
        """The share is judged on every prefix, so none of the 120 orders of the five measured
        windows may trip it. The worst judgeable prefix is 150 of 4,887 = 3.069 %.
        """
        for order in itertools.permutations(MEASURED_QUARANTINE):
            records_read = quarantined = 0
            for index, (_window, read, held) in enumerate(order):
                records_read += read
                quarantined += held
                _verify_range(
                    records_read=records_read,
                    quarantined=quarantined,
                    projected=[v for v, _, _ in order[: index + 1]],
                    not_attempted=[v for v, _, _ in order[index + 1 :]],
                )

    def test_the_range_ceiling_is_in_rows_not_only_in_percent(self):
        """On the largest real day the range share allows `⌊0.05·4596⌋ = 229` rows, but only
        over two windows or more: the test below gives the other price.
        """
        _verify_range(records_read=4596, quarantined=229)
        with pytest.raises(project.RangeQuarantineShareExceeded):
            _verify_range(records_read=4596, quarantined=230)

    def test_the_229_rows_are_not_the_price_of_a_day_run_alone(self):
        """The largest day run as its own range never reaches this share, so it can lose all
        but the 23 rows the window guard commits.
        """
        # One day alone, at the rate the window guard commits: the share says nothing.
        _verify_range(records_read=4596, quarantined=4573, projected=["2025-11-03"])
        # Nor at 230, where it does stop once there are two windows.
        _verify_range(records_read=4596, quarantined=230, projected=["2025-11-03"])
        with pytest.raises(project.RangeQuarantineShareExceeded):
            _verify_range(
                records_read=4596, quarantined=230, projected=["2025-11-03", "2025-11-04"]
            )

    def test_the_floor_is_derived_from_the_threshold_not_chosen(self):
        """From this denominator up one lone quarantine no longer exceeds the share: 1/19 is
        above 5 % and 1/20 is not.
        """
        floor = project.MIN_TO_JUDGE_RANGE_SHARE
        assert 1 > project.RANGE_QUARANTINE_THRESHOLD * (floor - 1)
        assert 1 <= project.RANGE_QUARANTINE_THRESHOLD * floor
        for records_read in range(floor, 6000):
            _verify_range(records_read=records_read, quarantined=1)

    def test_at_the_floor_the_share_already_judges(self):
        floor = project.MIN_TO_JUDGE_RANGE_SHARE
        _verify_range(records_read=floor - 1, quarantined=floor - 1)
        with pytest.raises(project.RangeQuarantineShareExceeded):
            _verify_range(records_read=floor, quarantined=floor)

    def test_the_gap_between_the_two_floors_is_measured_not_assumed(self):
        """Three windows of 6 with 2 quarantined each lose 33 % and neither guard sees it. The
        smallest real day holds 291 organisations, so the gap is left declared.
        """
        _verify_range(
            records_read=18, quarantined=6, projected=["2025-01-01", "2025-01-02", "2025-01-03"]
        )
        for _ in range(3):
            project._verify_quarantine_rate(
                day_window="2025-01-01", records_read=6, quarantined=2
            )

    def test_a_single_window_range_is_not_a_range(self):
        """With one window both guards would judge the same number, and 289 of 291 is
        committed on purpose.
        """
        _verify_range(records_read=291, quarantined=289, projected=["2026-09-03"])
        with pytest.raises(project.RangeQuarantineShareExceeded):
            _verify_range(
                records_read=291, quarantined=289, projected=["2026-09-03", "2026-09-04"]
            )

    def test_the_message_carries_both_terms_percent_threshold_population(self):
        """The population differs from the window's: only the projected windows."""
        with pytest.raises(project.RangeQuarantineShareExceeded) as excinfo:
            _verify_range(
                records_read=4596,
                quarantined=460,
                projected=["2025-11-03", "2025-11-04"],
                not_attempted=["2025-11-05", "2025-11-06"],
            )

        message = str(excinfo.value)
        assert "460" in message
        assert "4596" in message
        assert "10.009%" in message  # 460/4596, with three decimals
        assert f"{project.RANGE_QUARANTINE_THRESHOLD:.1%}" in message
        # The constant against itself proves nothing about the name;
        # `test_the_population_name_is_checked_against_the_arithmetic` does.
        assert project.RANGE_QUARANTINE_POPULATION.format(day_windows=2) in message

    def test_the_message_says_projected_failed_and_not_attempted(self):
        """What was attempted, what failed and where to resume, without reading as complete."""
        with pytest.raises(project.RangeQuarantineShareExceeded) as excinfo:
            _verify_range(
                records_read=1000,
                quarantined=500,
                projected=["2025-01-01", "2025-01-03"],
                not_attempted=["2025-01-04", "2025-01-05", "2025-01-06"],
                with_failure=["2025-01-02"],
            )

        error = excinfo.value
        assert error.projected == ("2025-01-01", "2025-01-03")
        assert error.not_attempted == ("2025-01-04", "2025-01-05", "2025-01-06")
        assert error.with_failure == ("2025-01-02",)
        message = str(error)
        assert "2025-01-02" in message  # the failed one, by name
        assert "2025-01-04" in message and "2025-01-06" in message  # the pending ones
        assert "not been attempted" in message.lower()


class TestEdgeOfTheLastWindowOfTheRange:
    """The share tripping on the last window leaves nothing to resume, so the report must
    say something else than for a run stopped halfway.
    """

    def test_without_pending_windows_report_promises_none_to_resume(self):
        """500 of 9,192 (5.44 %) over two committed windows."""
        with pytest.raises(project.RangeQuarantineShareExceeded) as excinfo:
            _verify_range(
                records_read=9192,
                quarantined=500,
                projected=["2025-01-01", "2025-01-02"],
                not_attempted=[],
            )

        error = excinfo.value
        message = str(error)
        assert error.not_attempted == ()
        assert error.whole_range_attempted is True
        # No promise of a window that does not exist.
        assert "resuming from the first window that was not attempted" not in message
        # Nor is a run that reached the end called stopped.
        assert "the run stops at" not in message
        # What is true.
        assert "no window is left to attempt" in message
        assert "The whole range was attempted" in message

    def test_with_pending_windows_the_report_still_says_where_to_resume(self):
        """The control for the test above: a run stopped halfway still says where to resume."""
        with pytest.raises(project.RangeQuarantineShareExceeded) as excinfo:
            _verify_range(
                records_read=9192,
                quarantined=500,
                projected=["2025-01-01", "2025-01-02"],
                not_attempted=["2025-01-03", "2025-01-04"],
            )

        error = excinfo.value
        message = str(error)
        assert error.whole_range_attempted is False
        assert "the run stops at '2025-01-02'" in message
        assert "resuming from the first window that was not attempted" in message
        assert "2 window(s) have NOT been attempted (2025-01-03..2025-01-04)" in message
        assert "The whole range was attempted" not in message
DAYS_OF_2025 = 365


class TestRangeShareAtYearScale:
    """The range projection over 365 windows, at measured sizes."""

    def _measured_size(self, day_window: str) -> tuple[int, int]:
        """The size of one of the five measured windows, rotating."""
        day = date.fromisoformat(day_window)
        _, records_read, quarantined = MEASURED_QUARANTINE[day.toordinal() % len(MEASURED_QUARANTINE)]
        return records_read, quarantined

    def test_a_year_like_the_measured_one_projects_whole(self, monkeypatch):
        """A threshold that stopped this year would have to be turned off to backfill."""
        attempted = window_plan(monkeypatch, self._measured_size)

        summary = project_range(object(), JANUARY, NEW_YEARS_EVE)

        assert len(attempted) == DAYS_OF_2025
        assert summary["day_windows"] == DAYS_OF_2025
        assert summary["failures"] == 0
        assert summary["records_read"] > 1_000_000  # a real range population
        assert summary["quarantined"] / summary["records_read"] < project.RANGE_QUARANTINE_THRESHOLD

    def test_a_99_percent_year_the_window_lets_through_stops_on_day_2(
        self, monkeypatch
    ):
        """4,573 of 4,596 passes the window guard every day. The share stops at the second
        window: 9,192 read instead of 1,677,540.
        """
        attempted = window_plan(monkeypatch, lambda _day: (4596, 4573))

        with pytest.raises(project.RangeQuarantineShareExceeded) as excinfo:
            project_range(object(), JANUARY, NEW_YEARS_EVE)

        error = excinfo.value
        assert attempted == ["2025-01-01", "2025-01-02"]
        assert error.projected == ("2025-01-01", "2025-01-02")
        assert error.records_read == 2 * 4596
        assert len(error.not_attempted) == DAYS_OF_2025 - 2
        assert error.not_attempted[0] == "2025-01-03"
        assert error.not_attempted[-1] == "2025-12-31"

    def test_a_year_at_4_5_percent_passes_and_one_at_5_5_stops(self, monkeypatch):
        """What separates 0.05 from 4 % and 6.5 %: a year at 4.5 % passes and at 5.5 % stops."""
        attempted = window_plan(monkeypatch, lambda _day: (10000, 450))
        summary = project_range(object(), JANUARY, NEW_YEARS_EVE)
        assert summary["day_windows"] == DAYS_OF_2025
        assert len(attempted) == DAYS_OF_2025

        window_plan(monkeypatch, lambda _day: (10000, 550))
        with pytest.raises(project.RangeQuarantineShareExceeded):
            project_range(object(), JANUARY, NEW_YEARS_EVE)

    def test_failing_windows_stay_out_of_the_denominator(self, monkeypatch):
        """A failed window adds no `records_read`: half the range fails and the denominator is
        the other half's.
        """

        failed = ("2025-01-01", "2025-01-02", "2025-01-03")

        def plan(day_window):
            if day_window in failed:
                return versioned_grants.EmptyBatch(f"{day_window}: L1 holds what L0 no longer brings")
            return (1000, 100)

        window_plan(monkeypatch, plan)

        with pytest.raises(project.RangeQuarantineShareExceeded) as excinfo:
            project_range(object(), JANUARY, NEW_YEARS_EVE)

        error = excinfo.value
        # The denominator is still the two projected windows: 200/2,000, not 200/5,000.
        assert error.with_failure == failed
        assert error.projected == ("2025-01-04", "2025-01-05")
        assert error.records_read == 2000
        assert error.quarantined == 200

    def test_the_share_is_evaluated_by_prefixes_and_that_is_the_decision(self, monkeypatch):
        """The same windows give a different verdict by order: ten at 90 % first stop the run,
        last they are diluted to 9,000 of 365,000 = 2.47 %.
        """
        broken_at_start = {(JANUARY + timedelta(days=n)).isoformat() for n in range(10)}
        attempted_at_start = window_plan(
            monkeypatch,
            lambda v: (1000, 900) if v in broken_at_start else (1000, 0),
        )
        with pytest.raises(project.RangeQuarantineShareExceeded) as excinfo:
            project_range(object(), JANUARY, NEW_YEARS_EVE)
        assert excinfo.value.projected == ("2025-01-01", "2025-01-02")
        assert len(attempted_at_start) == 2  # 363 days with nothing written

        broken_at_end = {(NEW_YEARS_EVE - timedelta(days=n)).isoformat() for n in range(10)}
        attempted = window_plan(
            monkeypatch,
            lambda v: (1000, 900) if v in broken_at_end else (1000, 0),
        )
        summary = project_range(object(), JANUARY, NEW_YEARS_EVE)
        assert len(attempted) == DAYS_OF_2025
        assert summary["quarantined"] == 9000
        assert summary["quarantined"] / summary["records_read"] < project.RANGE_QUARANTINE_THRESHOLD

    def test_on_completion_it_sees_the_window_that_trips_the_share(self, monkeypatch):
        """The window line is printed before the share stops the run."""
        window_plan(monkeypatch, lambda _day: (4596, 4573))
        seen: list[str] = []

        with pytest.raises(project.RangeQuarantineShareExceeded):
            project_range(object(), JANUARY, NEW_YEARS_EVE, on_complete=lambda r: seen.append(r.day_window))

        assert seen == ["2025-01-01", "2025-01-02"]


#: The 2,739 real organisations of 2025-11-20. With the full taxonomy 0 are
#: quarantined; without instrument 1, 2,438 (89.01 %), under `QUARANTINE_THRESHOLD`.
F_REAL_DAY_2025 = "organisations_2025-11-20"
REAL_WINDOW_2025 = "2025-11-20"
REAL_QUARANTINE_WITHOUT_SUBSIDY = 2438
REAL_ORGANISATIONS_2025 = 2739


def _load_real_2025_day_into_l0(conn) -> None:
    """The real day with the page structure it was captured with: nothing is made up or
    subsampled.
    """
    fixture = load(f"{F_REAL_DAY_2025}.json")
    records = fixture["registros"]
    start = 0
    for page in fixture["paginas_capturadas"]:
        survivors = page["recibidos"] - page["descartados"]
        redacted_pages.save_page(
            conn,
            source=redacted_pages.SOURCE_BDNS,
            endpoint=bdns.GRANTS_ENDPOINT,
            day_window=REAL_WINDOW_2025,
            page_size=fixture["page_size_capturado"],
            page=page["numero"],
            total_elements=fixture["total_elements"],
            records=records[start : start + survivors],
            discarded=page["descartados"],
            source_url=f"{fixture['url_pagina_0']}&_pagina={page['numero']}",
        )
        start += survivors
    assert start == len(records) == REAL_ORGANISATIONS_2025


@pytest.mark.db
class TestRangeShareOnRealPopulation:
    """The range share through the projection, on the real day with the dominant
    instrument missing: the window commits and the share is what stops the run.
    """

    def test_it_stops_the_run_naming_the_two_real_figures(self, conn):
        _load_real_2025_day_into_l0(conn)
        load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))

        with pytest.raises(project.RangeQuarantineShareExceeded) as excinfo:
            project_range(conn, date(2025, 11, 20), date(2025, 11, 30))

        error = excinfo.value
        assert error.records_read == REAL_ORGANISATIONS_2025
        assert error.quarantined == REAL_QUARANTINE_WITHOUT_SUBSIDY
        # Two committed windows, the real day and the 21st, which L0 does not hold.
        assert error.projected == (REAL_WINDOW_2025, "2025-11-21")
        assert len(error.not_attempted) == 9
        assert error.not_attempted[0] == "2025-11-22"
        message = str(error)
        assert str(REAL_QUARANTINE_WITHOUT_SUBSIDY) in message
        assert str(REAL_ORGANISATIONS_2025) in message
        # The empty 21st adds a window and no denominator, and the population name says so.
        assert (
            f"{REAL_QUARANTINE_WITHOUT_SUBSIDY} of the {REAL_ORGANISATIONS_2025} "
            "organisation records that L0 held for the 2 window(s) of the range "
            "that were projected in quarantine"
        ) in message

    def test_committed_data_stays_written_because_the_share_undoes_nothing(self, conn):
        """Each window commits before the share looks, so 301 grants and 2,438 quarantine rows
        stay: stopping does not undo.
        """
        _load_real_2025_day_into_l0(conn)
        load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))

        with pytest.raises(project.RangeQuarantineShareExceeded):
            project_range(conn, date(2025, 11, 20), date(2025, 11, 30))

        current_rows = versioned_grants.current_rows(conn, day_window=REAL_WINDOW_2025)
        pending = quarantine.quarantine_pending(conn, day_window=REAL_WINDOW_2025)
        assert len(current_rows) == REAL_ORGANISATIONS_2025 - REAL_QUARANTINE_WITHOUT_SUBSIDY
        assert len(pending) == REAL_QUARANTINE_WITHOUT_SUBSIDY

    def test_the_reference_day_run_as_a_range_is_still_clean(
        self, conn
    ):
        """289 of 291 run as a one-day range commits and exits clean."""
        load_fixture_into_l0(conn)
        load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))

        summary = project_range(conn, date(2026, 9, 3), date(2026, 9, 3))

        assert summary["day_windows"] == 1
        assert summary["failures"] == 0
        assert summary["records_read"] == 291
        assert summary["quarantined"] == 289
        assert len(quarantine.quarantine_pending(conn, day_window=DAY_WINDOW)) == 289

    def test_a_one_day_call_does_not_reach_the_range_share(self, conn):
        """The scheduled projection runs one day per call, so the range share cannot fire."""
        _load_real_2025_day_into_l0(conn)
        load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))

        summary = project_range(conn, date(2025, 11, 20), date(2025, 11, 20))

        assert summary["failures"] == 0
        assert summary["day_windows"] == 1
        assert summary["quarantined"] == REAL_QUARANTINE_WITHOUT_SUBSIDY
        current_rows = versioned_grants.current_rows(conn, day_window=REAL_WINDOW_2025)
        assert len(current_rows) == REAL_ORGANISATIONS_2025 - REAL_QUARANTINE_WITHOUT_SUBSIDY

    def test_positive_control_same_day_with_full_taxonomy_enters_whole(self, conn):
        """The same range with the full taxonomy: all 2,739 go in."""
        _load_real_2025_day_into_l0(conn)
        load_instrument_taxonomy(conn)

        summary = project_range(conn, date(2025, 11, 20), date(2025, 11, 30))

        assert summary["day_windows"] == 11
        assert summary["records_read"] == REAL_ORGANISATIONS_2025
        assert summary["quarantined"] == 0
        assert len(versioned_grants.current_rows(conn, day_window=REAL_WINDOW_2025)) == REAL_ORGANISATIONS_2025

    def test_main_exits_non_zero_and_report_does_not_say_range_complete(
        self, conn, monkeypatch, capsys
    ):
        """The report is parsed and asserted on `day_windows` and `new`: a caption or a date
        would also come from the per-window lines.
        """
        _load_real_2025_day_into_l0(conn)
        load_instrument_taxonomy(conn, exclude_ids=frozenset({GRANT_INSTRUMENT_ID}))
        conn.commit()
        monkeypatch.setattr(project, "open_for_writing", open_without_lock(conn))
        monkeypatch.setattr("sys.argv", ["projection", "2025-11-20", "2025-11-30"])

        with pytest.raises(SystemExit) as excinfo:
            project._main()

        assert excinfo.value.code != 0
        output = capsys.readouterr().out
        report = printed_report(output, "PARTIAL summary")
        assert report["day_windows"] == 2  # the real day and the 21st, which L0 does not hold
        assert report["records_read"] == REAL_ORGANISATIONS_2025
        assert report["quarantined"] == REAL_QUARANTINE_WITHOUT_SUBSIDY
        assert report["new"] == REAL_ORGANISATIONS_2025 - REAL_QUARANTINE_WITHOUT_SUBSIDY
        assert report["failures"] == 0
