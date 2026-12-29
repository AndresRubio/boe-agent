"""The BOE projection command over a range: documents in L0 to contracts in L1, with no
network. The fixture's figures, which much below is counted against: on 2025-03-12,
46 notices, 29 formalizations, 17 without award, 0 quarantined, 30 contracts. On
2025-08-15, 1 notice and 0 formalizations, since it is a tender.
"""

from __future__ import annotations

import itertools
import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.support.connections import database_dsn
from tests.support.network_scanner import imported_network_names
from tests.support.event_log import captured
from tests.support.connections import FakeConnection

from boe_agent.commands import project_boe
from boe_agent.db import contracts, verbatim_documents as docs, boe_observations
from boe_agent.db.connection import connect_db
from boe_agent.domain.errors import IngestError
from boe_agent.parsing import notices
from boe_agent.parsing.grants import NaturalPersonInL1

DAY_WINDOW = "2025-03-12"

#: Three windows. The middle one is the fixture; the other two are the same notices with
#: shifted identifiers, because a current contract is unique by notice and not by window.
PREVIOUS_WINDOW = "2025-03-10"
MIDDLE_WINDOW = "2025-03-11"

#: What the fixture day produces, measured with `notices.parse` over the 46 files, so
#: that expected figures do not come from the code under test.
FORMALIZATIONS_OF_THE_DAY = 29
NOTICES_OF_THE_DAY = 46


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _identifiers_of_the_day() -> list[str]:
    # From the manifest: a prefix glob would drop 9001 and 9002 silently.
    manifest = json.loads(
        open("tests/fixtures/boe/manifest.json", encoding="utf-8").read()
    )
    return list(manifest[DAY_WINDOW]["saved"])


def _shifted(identifier: str, shift: int) -> str:
    """The same notice with another number, for another window. The year must stay
    (`l0_documents_year_matches_window`).
    """
    if not shift:
        return identifier
    prefix, number = identifier.rsplit("-", 1)
    return f"{prefix}-{int(number) + shift}"


def _load_l0(
    conn,
    count_rows: int | None = None,
    transform=None,
    day_window: str = DAY_WINDOW,
    shift: int = 0,
) -> list[str]:
    """Puts the fixture's notices in L0 and returns the identifiers as stored."""
    saved = []
    for identifier in _identifiers_of_the_day():
        path = f"tests/fixtures/boe/notices/{identifier}.xml"
        text = open(path, encoding="utf-8").read()
        if transform is not None:
            text = transform(identifier, text)
        stored = _shifted(identifier, shift)
        docs.save_document(
            conn, source=docs.SOURCE_BOE, endpoint=docs.NOTICE_ENDPOINT,
            day_window=day_window, document_id=stored, content=text,
            source_url=f"https://www.boe.es/diario_boe/xml.php?id={stored}",
        )
        saved.append(stored)
        if count_rows is not None and len(saved) >= count_rows:
            break
    return saved


def _is_formalization(identifier: str, text: str) -> bool:
    try:
        notices.parse(text, identifier)
    except notices.NotAFormalization:
        return False
    return True


def _break_formalizations(count: int | None):
    """A `transform` that breaks the `Adjudicatarios` header of the first `count`
    formalizations (all if None). Tenders never go to quarantine, so breaking one would
    move no numerator.
    """
    return _BreakFormalizations(count)


class _BreakFormalizations:
    """The `transform` of `_break_formalizations`; records what it broke in `broken`."""

    def __init__(self, count: int | None) -> None:
        self.count = count
        self.broken: list[str] = []

    def __call__(self, identifier: str, text: str) -> str:
        if self.count is not None and len(self.broken) >= self.count:
            return text
        if not _is_formalization(identifier, text):
            return text
        self.broken.append(identifier)
        return text.replace("Adjudicatarios", "Agraciados")



@pytest.mark.db
class TestTheCommandLine:
    """`_main` once used the connection after closing it to name the quarantines, a path
    taken only when there are some.
    """

    def _run_it(self, conn, monkeypatch, capsys, day_window=DAY_WINDOW):
        monkeypatch.setattr(project_boe, "open_for_writing", lambda: conn)
        monkeypatch.setattr(project_boe.sys, "argv",
                            ["project_boe", day_window])
        code: int | str | None = 0
        try:
            project_boe._main()
        except SystemExit as exc:
            code = exc.code
        return code, capsys.readouterr()

    def test_a_day_with_quarantine_exits_1_and_names_which(self, conn, monkeypatch, capsys):
        def break_it(identifier, text):
            if identifier == "BOE-B-2025-8960":
                return text.replace("Adjudicatarios", "Agraciados")
            return text

        _load_l0(conn, transform=break_it)
        code, output = self._run_it(conn, monkeypatch, capsys)
        assert code == 1
        # The identifier and not only the count: a bare number does not say which to look at.
        assert "BOE-B-2025-8960" in output.err
        assert "no_awardees" in output.err

    def test_an_unfetched_window_is_not_confused_with_a_contractless_day(
        self, conn, monkeypatch, capsys
    ):
        # `project_window` raises instead of returning zeros, which would read as a day with no
        # contracts.
        with pytest.raises(ExpectedWindowWithoutDocuments):
            self._run_it(conn, monkeypatch, capsys, day_window="2099-01-01")


ExpectedWindowWithoutDocuments = project_boe.WindowWithoutDocuments


def _formalizations_without_reflection(conn) -> tuple:
    """`(numerator, denominator)` of `contracts / L0 formalizations with no contract and no
    quarantine`.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT numerator, denominator FROM v_coverage WHERE ledger = 'contracts'"
            " AND figure = 'L0 formalizations with neither contract nor quarantine'"
            " AND day_window IS NULL"
        )
        return cur.fetchone()


def _counted_formalizations(conn) -> tuple[int, int]:
    """The same row counted with the parser."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT ON (document_id) document_id, content FROM l0_documents"
            " WHERE endpoint = 'notice' ORDER BY document_id, fetched_at DESC"
        )
        formalizations = {d for d, text in cur.fetchall() if _is_formalization(d, text)}
        cur.execute(
            "SELECT document_id FROM contracts WHERE valid_to IS NULL UNION"
            " SELECT document_id FROM contract_quarantine WHERE resolved_at IS NULL"
        )
        in_l1 = {d for (d,) in cur.fetchall()}
    return len(formalizations - in_l1), len(formalizations)


@pytest.mark.db
class TestL0FormalizationsShowInL1:
    """A day fetched and not projected leaves its formalizations unaccounted for; projected,
    none, quarantined ones included. A tender never counts.
    """

    def test_fetched_unprojected_and_projected(self, conn):
        _load_l0(conn)
        assert _formalizations_without_reflection(conn) == _counted_formalizations(conn) == (
            FORMALIZATIONS_OF_THE_DAY, FORMALIZATIONS_OF_THE_DAY,
        )

        project_boe.project_window(conn, DAY_WINDOW)

        assert _formalizations_without_reflection(conn) == _counted_formalizations(conn) == (
            0, FORMALIZATIONS_OF_THE_DAY,
        )

    def test_a_quarantined_formalization_is_in_l1(self, conn):
        break_it = _break_formalizations(1)
        _load_l0(conn, transform=break_it)
        project_boe.project_window(conn, DAY_WINDOW)

        (broken,) = break_it.broken
        pending = {d for d, _, _ in contracts.quarantine_pending(conn, DAY_WINDOW)}
        assert pending == {broken}
        assert _formalizations_without_reflection(conn) == _counted_formalizations(conn) == (
            0, FORMALIZATIONS_OF_THE_DAY,
        )

    def test_tenders_do_not_count(self, conn):
        # All 46 notices with the 29 formalizations turned into tenders: 0 of 0.
        tenders = 0

        def only_tenders(identifier, text):
            nonlocal tenders
            if _is_formalization(identifier, text):
                return text.replace("Formalización contrato", "Licitación")
            tenders += 1
            return text

        _load_l0(conn, transform=only_tenders)
        assert tenders == NOTICES_OF_THE_DAY - FORMALIZATIONS_OF_THE_DAY
        assert _formalizations_without_reflection(conn) == _counted_formalizations(conn) == (0, 0)


# ---------------------------------------------------------------------------
# the range and its three guards
# ---------------------------------------------------------------------------


def _date_range(**kwargs) -> None:
    """The range check with its context arguments defaulted."""
    kwargs.setdefault("projected", ("2025-01-01", "2025-01-02"))
    project_boe._verify_range_quarantine_share(**kwargs)


def _day(**kwargs) -> None:
    kwargs.setdefault("day_window", "2025-01-01")
    project_boe._verify_day_not_wholly_quarantined(**kwargs)


def _guards_that_speak(plan: list[tuple[int, int]]) -> set[str]:
    """Which guards speak over a plan `[(formalizations, quarantined), ...]`, trying every
    prefix. It calls the real functions, so a changed threshold or floor shows here.
    """
    speaking: set[str] = set()
    f_running_total = q_running_total = 0
    projected: list[str] = []
    for index, (formalizations, quarantined) in enumerate(plan):
        day_window = f"2025-01-{index + 1:02d}"
        projected.append(day_window)
        f_running_total += formalizations
        q_running_total += quarantined
        try:
            project_boe._verify_day_not_wholly_quarantined(
                day_window=day_window,
                formalizations=formalizations,
                quarantined=quarantined,
                projected=tuple(projected),
            )
        except project_boe.WholeDayQuarantined:
            speaking.add("day")
        try:
            project_boe._verify_range_quarantine_share(
                formalizations=f_running_total,
                quarantined=q_running_total,
                projected=tuple(projected),
            )
        except project_boe.RangeQuarantineShareExceeded:
            speaking.add("date_range")
    return speaking


class TestRangeThresholdIsDeclaredIntent:
    """The threshold is a chosen value, not derived from the corpus. These check where it
    sits and its exact edge: 25 of 100 passes, 26 stops.
    """

    def test_it_does_not_refute_what_the_corpus_admits(self):
        """29 formalizations with 0 events admit a real rate of up to 9.81 % at 95 % and
        14.68 % at 99 %. A threshold below that would stop the first month.
        """
        assert project_boe.BOE_RANGE_QUARANTINE_THRESHOLD > 0.0981
        assert project_boe.BOE_RANGE_QUARANTINE_THRESHOLD > 0.1468
        # The corpus at its own upper bound stops nothing: 3 of 29 is 10.34 %.
        _date_range(formalizations=29, quarantined=3)

    def test_the_exact_edge_does_not_trip_and_the_next_does(self):
        """The comparison is `<=`: exactly a quarter passes."""
        _date_range(formalizations=100, quarantined=25)
        with pytest.raises(project_boe.RangeQuarantineShareExceeded):
            _date_range(formalizations=100, quarantined=26)


class TestTwoFloorsOfTheRangeShare:
    """BDNS has a 33 % band that neither of its two guards sees; here it is enumerated."""

    def test_a_single_window_range_is_not_a_range(self):
        """A single window has its own judge, the day guard, and over a denominator of 1 a rate
        is only 0 % or 100 %.
        """
        _date_range(formalizations=100, quarantined=90, projected=("2025-01-01",))
        with pytest.raises(project_boe.RangeQuarantineShareExceeded):
            _date_range(
                formalizations=100,
                quarantined=90,
                projected=("2025-01-01", "2025-01-02"),
            )

    def test_at_the_formalization_floor_the_share_already_judges(self):
        """The floor sits where the guards stop overlapping: with 1 formalization, above 25 % is
        `1 of 1`, which the day guard already stops.
        """
        assert project_boe.MIN_FORMALIZATIONS_TO_JUDGE_RANGE == 2
        _date_range(formalizations=1, quarantined=1)  # below the floor
        with pytest.raises(project_boe.WholeDayQuarantined):
            _day(formalizations=1, quarantined=1)  # and the day guard does speak
        with pytest.raises(project_boe.RangeQuarantineShareExceeded):
            _date_range(formalizations=2, quarantined=1)

    def test_no_blind_band_remains_between_the_two_floors(self):
        """Every plan of two and three windows with up to 4 formalizations a day: none above the
        threshold escapes both guards.
        """
        possible_days = [(f, q) for f in range(5) for q in range(f + 1)]
        unseen = []
        for window_count in (2, 3):
            for plan in itertools.product(possible_days, repeat=window_count):
                f_total = sum(f for f, _ in plan)
                q_total = sum(q for _, q in plan)
                if f_total == 0:
                    continue
                if q_total <= project_boe.BOE_RANGE_QUARANTINE_THRESHOLD * f_total:
                    continue
                if not _guards_that_speak(list(plan)):
                    unseen.append(plan)
        assert unseen == [], (
            f"plans above the threshold that no guard sees: {unseen[:5]}"
        )

    def test_a_failed_window_does_not_count_for_the_window_floor(self):
        """A failed window adds neither formalizations nor a window, or a day with no edition
        plus one projected window would count as two.
        """
        _date_range(
            formalizations=29,
            quarantined=26,
            projected=("2025-01-02",),
            with_failure=("2025-01-01",),
        )
        # With two really projected, the same rate does speak.
        with pytest.raises(project_boe.RangeQuarantineShareExceeded):
            _date_range(
                formalizations=29,
                quarantined=26,
                projected=("2025-01-02", "2025-01-03"),
                with_failure=("2025-01-01",),
            )

    def test_the_only_floor_gap_is_below_the_window_floor(self):
        """The one gap left open: a single window with 4 of 5 quarantined passes both guards.
        The command line still exits non-zero.
        """
        assert _guards_that_speak([(5, 4)]) == set()
        # The same rate is seen as soon as there are windows to compose.
        assert "date_range" in _guards_that_speak([(5, 4), (5, 4)])


class TestDayGuardIsNotDilutedAndHasNoFloor:
    """The range share is diluted by clean days, so a whole day lost has its own guard. It
    has no denominator floor on purpose.
    """

    def test_a_day_without_formalizations_is_not_judged(self):
        """17 of the 46 fixture notices are tenders and 2025-08-15 is all tender: empty is not
        broken.
        """
        _day(formalizations=0, quarantined=0)

    def test_a_day_left_with_one_contract_does_not_stop(self):
        """28 of 29 does not stop: this guard looks for whole days, not high rates."""
        _day(formalizations=FORMALIZATIONS_OF_THE_DAY, quarantined=28)
        with pytest.raises(project_boe.WholeDayQuarantined):
            _day(formalizations=FORMALIZATIONS_OF_THE_DAY, quarantined=29)

    def test_the_message_names_the_window_its_figure_and_population(self):
        """The population is formalizations: tenders in the denominator would dilute the rate."""
        with pytest.raises(project_boe.WholeDayQuarantined) as excinfo:
            _day(day_window="2025-03-12", formalizations=29, quarantined=29)

        message = str(excinfo.value)
        assert "2025-03-12" in message
        # Written by hand: comparing the constant with itself would pass with any text.
        assert (
            "29 of the 29 formalizations that L0 held for the window ended in quarantine"
        ) in message
        assert "100.000%" in message


class TestRangeShareMessage:
    """The population must carry a figure, or a name that means the opposite would pass."""

    def test_it_carries_both_terms_percentage_threshold_and_population(self):
        with pytest.raises(project_boe.RangeQuarantineShareExceeded) as excinfo:
            _date_range(
                formalizations=40,
                quarantined=11,
                projected=("2025-01-01", "2025-01-02"),
                not_attempted=("2025-01-03",),
            )

        message = str(excinfo.value)
        assert "11" in message
        assert "40" in message
        assert "27.500%" in message  # 11/40, with three decimals
        assert f"{project_boe.BOE_RANGE_QUARANTINE_THRESHOLD:.1%}" in message

    def test_the_population_name_is_checked_against_the_arithmetic(self):
        """The whole sentence by hand, with the number of windows inside it."""
        with pytest.raises(project_boe.RangeQuarantineShareExceeded) as excinfo:
            _date_range(
                formalizations=40,
                quarantined=11,
                projected=("2025-01-01", "2025-01-02"),
                with_failure=("2025-01-03",),
            )

        assert (
            "11 of the 40 formalizations that L0 held for the 2 window(s) of the range "
            "that were projected in quarantine"
        ) in str(excinfo.value)

    def test_failed_windows_add_no_denominator_and_it_is_said(self):
        """A failed window read nothing, so the share covers only what was projected."""
        with pytest.raises(project_boe.RangeQuarantineShareExceeded) as excinfo:
            _date_range(
                formalizations=40,
                quarantined=11,
                projected=("2025-01-01", "2025-01-04"),
                with_failure=("2025-01-02", "2025-01-03"),
            )

        error = excinfo.value
        assert error.formalizations == 40
        assert error.with_failure == ("2025-01-02", "2025-01-03")
        message = str(error)
        assert "2 failed (2025-01-02, 2025-01-03)" in message
        assert "the 2 window(s) of the range that were projected" in message


class TestAbortFinishAndReportAreThreeGuards:
    """A run stopped half way and a range fully attempted ask different things of the
    operator.
    """

    def _stop(self, not_attempted):
        with pytest.raises(project_boe.RangeQuarantineShareExceeded) as excinfo:
            _date_range(
                formalizations=40,
                quarantined=30,
                projected=("2025-01-01", "2025-01-02"),
                not_attempted=not_attempted,
            )
        return excinfo.value

    def test_a_stop_midway_says_where_to_resume(self):
        error = self._stop(("2025-01-03", "2025-01-04"))
        assert error.whole_range_attempted is False
        message = str(error)
        assert "2 window(s) have NOT been attempted (2025-01-03..2025-01-04)" in message
        assert "Resume from 2025-01-03" in message
        assert "The range is not complete" in message

    def test_a_whole_dirty_range_says_there_is_nothing_to_resume(self):
        error = self._stop(())
        assert error.whole_range_attempted is True
        message = str(error)
        assert "no window is left to attempt" in message
        assert "ends dirty" in message
        assert "Resume from" not in message

    def test_the_two_outcomes_share_no_sentence(self):
        """Neither key sentence appears in the other report."""
        partial = str(self._stop(("2025-01-03",)))
        integer = str(self._stop(()))
        assert "The range is not complete" not in integer
        assert "ends dirty" not in partial

    def test_the_message_names_the_window_where_it_stopped_not_another(self):
        """The window named is the one where the run stopped, not the first of the range."""
        with pytest.raises(project_boe.RangeQuarantineShareExceeded) as excinfo:
            _date_range(
                formalizations=40,
                quarantined=30,
                projected=("2025-01-05", "2025-01-06", "2025-01-07"),
                not_attempted=("2025-01-08",),
            )

        message = str(excinfo.value)
        assert "the run stops at '2025-01-07'" in message
        assert "stops at '2025-01-05'" not in message

    def test_the_day_guard_also_names_its_own_window(self):
        with pytest.raises(project_boe.WholeDayQuarantined) as excinfo:
            _day(
                day_window="2025-01-07",
                formalizations=3,
                quarantined=3,
                projected=("2025-01-05", "2025-01-06", "2025-01-07"),
            )
        assert "the run stops at '2025-01-07'" in str(excinfo.value)

    def test_the_four_captions_are_four_different_texts(self):
        """The first line tells the operator whether to resume, look at the rate or look at one
        day.
        """
        captions = {
            project_boe.WholeDayQuarantined.PARTIAL_CAPTION,
            project_boe.WholeDayQuarantined.WHOLE_CAPTION,
            project_boe.RangeQuarantineShareExceeded.PARTIAL_CAPTION,
            project_boe.RangeQuarantineShareExceeded.WHOLE_CAPTION,
        }
        assert len(captions) == 4
        assert all("summary" in r for r in captions)


# ---------------------------------------------------------------------------
# the range at month and year scale, without Postgres
# ---------------------------------------------------------------------------


def _result(day_window: str, formalizations: int, quarantined: int, partials: int = 0):
    """A window of the plan: one contract per formalization not quarantined."""
    return project_boe.Result(
        day_window=day_window,
        documents=formalizations,
        formalizations=formalizations,
        without_award=0,
        contracts=formalizations - quarantined,
        unchanged=0,
        quarantined=quarantined,
        partials=partials,
    )


def _window_plan(monkeypatch, plan: dict) -> None:
    """Replaces `project_window` with the plan."""

    def fake(conn, day_window):
        entry = plan[day_window]
        if isinstance(entry, BaseException):
            raise entry
        return entry

    monkeypatch.setattr(project_boe, "project_window", fake)
    # The quarantine report reads the database and there is none here.
    monkeypatch.setattr(project_boe, "range_quarantine", lambda conn, day_windows: [])


def _main_with_plan(monkeypatch, plan, since: str, until: str) -> SystemExit:
    _window_plan(monkeypatch, plan)
    monkeypatch.setattr(project_boe, "open_for_writing", lambda: FakeConnection())
    monkeypatch.setattr("sys.argv", ["project_boe", since, until])

    with pytest.raises(SystemExit) as excinfo:
        project_boe._main()
    return excinfo.value


JANUARY = date(2025, 1, 1)
NEW_YEARS_EVE = date(2025, 12, 31)
DAYS_OF_2025 = 365


def _days(since: date, until: date) -> list[str]:
    return [d.isoformat() for d in project_boe.range_days(since, until)]


class TestFailedWindowIsNotFoldedAsZero:
    """364 failures and one clean window give 0 %: the failure count and the exit code have
    to speak.
    """

    def _a_year_with_a_single_good_window(self, quarantined: int) -> dict:
        cleaned = "2025-07-01"
        plan = {
            day: project_boe.WindowWithoutDocuments(f"{day}: no notices")
            for day in _days(JANUARY, NEW_YEARS_EVE)
        }
        plan[cleaned] = _result(cleaned, FORMALIZATIONS_OF_THE_DAY, quarantined)
        return plan

    def test_364_failures_and_one_clean_window_give_a_share_of_zero(self, monkeypatch):
        """The share does not trip, and the summary must not read as a projected year."""
        _window_plan(monkeypatch, self._a_year_with_a_single_good_window(0))
        summary = project_boe.project_range(FakeConnection(), JANUARY, NEW_YEARS_EVE)

        assert summary["failures"] == DAYS_OF_2025 - 1
        assert summary["day_windows"] == 1
        assert summary["quarantined"] == 0
        assert summary["formalizations"] == FORMALIZATIONS_OF_THE_DAY
        # 0 % says nothing: the denominator is 29 of some 10,600 formalizations in a year.
        assert summary["quarantined"] == 0 * summary["formalizations"]

    def test_the_364_add_no_denominator_and_the_exit_code_says_so(
        self, monkeypatch, capsys
    ):
        """The exit message must say that the share does not cover the year."""
        output = _main_with_plan(
            monkeypatch,
            self._a_year_with_a_single_good_window(0),
            JANUARY.isoformat(),
            NEW_YEARS_EVE.isoformat(),
        )
        assert output.code != 0
        assert "364 of 365 windows failed" in str(output)
        assert "add NO denominator to any rate" in str(output)
        assert "COMPLETE summary" in capsys.readouterr().out

    def test_a_failed_window_does_not_advance_the_range_window_floor(
        self, monkeypatch
    ):
        """`project_range` keeps failures apart from projected windows. A Sunday, 10 of 29 and a
        clean day end at 10 of 58; folding the failure in would stop on the Monday.
        """
        days = _days(date(2025, 1, 1), date(2025, 1, 3))
        plan = {
            days[0]: project_boe.WindowWithoutDocuments("Sunday with no edition"),
            days[1]: _result(days[1], FORMALIZATIONS_OF_THE_DAY, 10),
            days[2]: _result(days[2], FORMALIZATIONS_OF_THE_DAY, 0),
        }
        _window_plan(monkeypatch, plan)
        summary = project_boe.project_range(
            FakeConnection(), date(2025, 1, 1), date(2025, 1, 3)
        )

        assert summary["failures"] == 1
        assert summary["day_windows"] == 2
        assert summary["quarantined"] == 10
        assert summary["formalizations"] == 2 * FORMALIZATIONS_OF_THE_DAY

    def test_day_guard_sees_the_single_dirty_window_among_364_failures(
        self, monkeypatch
    ):
        """If that one window went whole to quarantine, the day guard speaks."""
        _window_plan(
            monkeypatch,
            self._a_year_with_a_single_good_window(FORMALIZATIONS_OF_THE_DAY),
        )
        with pytest.raises(project_boe.WholeDayQuarantined) as excinfo:
            project_boe.project_range(FakeConnection(), JANUARY, NEW_YEARS_EVE)

        assert excinfo.value.projected == ("2025-07-01",)
        assert len(excinfo.value.with_failure) == 181  # January to June


class TestRangeAtMonthScale:
    """31 windows of 29 formalizations."""

    def _month(self, quarantined_per_day) -> dict:
        days = _days(date(2025, 1, 1), date(2025, 1, 31))
        return {
            day: _result(day, FORMALIZATIONS_OF_THE_DAY, quarantined_per_day(index))
            for index, day in enumerate(days)
        }

    def test_a_clean_month_is_projected_whole(self, monkeypatch):
        _window_plan(monkeypatch, self._month(lambda i: 0))
        summary = project_boe.project_range(
            FakeConnection(), date(2025, 1, 1), date(2025, 1, 31)
        )
        assert summary["day_windows"] == 31
        assert summary["formalizations"] == 31 * FORMALIZATIONS_OF_THE_DAY
        assert summary["quarantined"] == 0

    def test_a_month_at_20_percent_reaches_the_report_whole(self, monkeypatch):
        """The month is the measurement: losing one in five must produce its figure, not a stop."""
        _window_plan(monkeypatch, self._month(lambda i: 5))  # 5/29 = 17.2 %
        summary = project_boe.project_range(
            FakeConnection(), date(2025, 1, 1), date(2025, 1, 31)
        )
        assert summary["day_windows"] == 31
        assert summary["quarantined"] == 155

    def test_a_month_at_41_percent_stops_at_window_2_of_31(self, monkeypatch):
        """12 of 29 is 41.4 %: the share speaks at window 2, leaving 29 unattempted."""
        _window_plan(monkeypatch, self._month(lambda i: 12))
        with pytest.raises(project_boe.RangeQuarantineShareExceeded) as excinfo:
            project_boe.project_range(
                FakeConnection(), date(2025, 1, 1), date(2025, 1, 31)
            )

        error = excinfo.value
        assert error.projected == ("2025-01-01", "2025-01-02")
        assert len(error.not_attempted) == 29
        assert error.not_attempted[0] == "2025-01-03"
        assert error.formalizations == 2 * FORMALIZATIONS_OF_THE_DAY
        assert error.quarantined == 24

    def test_day_guard_sees_a_day_lost_whole_at_the_end_of_a_clean_month(
        self, monkeypatch
    ):
        """29 of 870 is 3.33 %, which the range share never sees."""
        plan = self._month(lambda i: FORMALIZATIONS_OF_THE_DAY if i == 29 else 0)
        _window_plan(monkeypatch, plan)
        with pytest.raises(project_boe.WholeDayQuarantined) as excinfo:
            project_boe.project_range(
                FakeConnection(), date(2025, 1, 1), date(2025, 1, 31)
            )

        error = excinfo.value
        assert error.projected[-1] == "2025-01-30"
        assert error.not_attempted == ("2025-01-31",)
        # And the share, with the same totals, stays quiet.
        project_boe._verify_range_quarantine_share(
            formalizations=30 * FORMALIZATIONS_OF_THE_DAY,
            quarantined=FORMALIZATIONS_OF_THE_DAY,
            projected=error.projected,
        )

    def test_the_share_is_evaluated_by_prefixes_and_that_is_the_decision(self, monkeypatch):
        """The share is judged after every window, so order can decide: five days at 90 % stop
        the run at the start of a month and not at the end (130 of 899 = 14.5 %).
        """
        dirty_days = 5
        clean_first = self._month(lambda i: 26 if i >= 31 - dirty_days else 0)
        summary = None

        _window_plan(monkeypatch, clean_first)
        summary = project_boe.project_range(
            FakeConnection(), date(2025, 1, 1), date(2025, 1, 31)
        )
        assert summary["day_windows"] == 31
        assert summary["quarantined"] == 5 * 26

        dirty_first = self._month(lambda i: 26 if i < dirty_days else 0)
        _window_plan(monkeypatch, dirty_first)
        with pytest.raises(project_boe.RangeQuarantineShareExceeded) as excinfo:
            project_boe.project_range(
                FakeConnection(), date(2025, 1, 1), date(2025, 1, 31)
            )
        assert excinfo.value.projected == ("2025-01-01", "2025-01-02")


class TestReportOfAStoppedRun:
    """What `_main` prints, all an operator sees."""

    def _month_that_stops_at_2(self) -> dict:
        days = _days(date(2025, 1, 1), date(2025, 1, 31))
        return {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 12) for day in days}

    def test_the_partial_report_travels_whole_with_the_exception(self, monkeypatch):
        _window_plan(monkeypatch, self._month_that_stops_at_2())
        with pytest.raises(project_boe.RangeQuarantineShareExceeded) as excinfo:
            project_boe.project_range(
                FakeConnection(), date(2025, 1, 1), date(2025, 1, 31)
            )

        pending = excinfo.value.summary
        assert pending is not None
        assert pending["day_windows"] == 2
        assert pending["quarantined"] == 24
        assert pending["formalizations"] == 58

    def test_main_prints_the_whole_partial_report_not_the_word_None(
        self, monkeypatch, capsys
    ):
        """The block that composes the report could be deleted and print `None`."""
        output = _main_with_plan(
            monkeypatch, self._month_that_stops_at_2(), "2025-01-01", "2025-01-31"
        )
        printed = capsys.readouterr().out
        assert output.code != 0
        assert "None" not in printed
        assert "'day_windows': 2" in printed
        assert "'quarantined': 24" in printed

    def test_main_labels_PARTIAL_a_run_stopped_midway(self, monkeypatch, capsys):
        _main_with_plan(
            monkeypatch, self._month_that_stops_at_2(), "2025-01-01", "2025-01-31"
        )
        printed = capsys.readouterr().out
        assert project_boe.RangeQuarantineShareExceeded.PARTIAL_CAPTION in printed
        assert "COMPLETE" not in printed

    def test_main_does_not_label_PARTIAL_a_range_attempted_in_full(
        self, monkeypatch, capsys
    ):
        """The share trips on the last window: calling it PARTIAL would send the operator after
        a window that does not exist.
        """
        days = _days(date(2025, 1, 1), date(2025, 1, 3))
        plan = {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 0) for day in days}
        plan[days[-1]] = _result(days[-1], FORMALIZATIONS_OF_THE_DAY, 28)

        _main_with_plan(monkeypatch, plan, days[0], days[-1])
        printed = capsys.readouterr().out
        assert project_boe.RangeQuarantineShareExceeded.WHOLE_CAPTION in printed
        assert "PARTIAL" not in printed

    def test_the_two_guard_captions_come_out_different_from_main(
        self, monkeypatch, capsys
    ):
        """Stopping for a whole day and for the quota are told apart without reading on."""
        days = _days(date(2025, 1, 1), date(2025, 1, 5))
        by_day = {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 0) for day in days}
        by_day[days[1]] = _result(days[1], FORMALIZATIONS_OF_THE_DAY, 29)
        _main_with_plan(monkeypatch, by_day, days[0], days[-1])
        day_output = capsys.readouterr().out

        by_share = {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 12) for day in days}
        _main_with_plan(monkeypatch, by_share, days[0], days[-1])
        share_output = capsys.readouterr().out

        assert project_boe.WholeDayQuarantined.PARTIAL_CAPTION in day_output
        assert project_boe.RangeQuarantineShareExceeded.PARTIAL_CAPTION in share_output
        assert day_output.splitlines()[-1] != share_output.splitlines()[-1]

    def test_a_clean_range_exits_zero_and_says_so(self, monkeypatch, capsys):
        """The third outcome: no guard spoke."""
        days = _days(date(2025, 1, 1), date(2025, 1, 5))
        plan = {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 0) for day in days}
        _window_plan(monkeypatch, plan)
        monkeypatch.setattr(project_boe, "open_for_writing", lambda: FakeConnection())
        monkeypatch.setattr("sys.argv", ["project_boe", days[0], days[-1]])

        project_boe._main()  # no SystemExit at all

        printed = capsys.readouterr().out
        assert "no guard stopped it" in printed
        assert "PARTIAL" not in printed and "DIRTY" not in printed

    def test_range_ending_with_quarantine_under_share_does_not_exit_clean(
        self, monkeypatch, capsys
    ):
        """The third guard reports: under the quota the run goes on, but does not exit 0."""
        days = _days(date(2025, 1, 1), date(2025, 1, 5))
        plan = {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 2) for day in days}
        output = _main_with_plan(monkeypatch, plan, days[0], days[-1])

        assert output.code != 0
        assert "10 of the 145" in str(output)
        assert "under the quota" in str(output)
        assert "no guard stopped it" in capsys.readouterr().out


class TestStopIsNotDowngradedToWindowFailure:
    """The stops and the natural person constraint propagate raw; raised inside the
    recording `try` they would become counters.
    """

    def test_an_unforeseen_error_aborts_the_run_instead_of_being_counted(
        self, monkeypatch
    ):
        """An unforeseen `IngestError` aborts: what is recorded is an allow list."""

        class UnforeseenError(IngestError):
            pass

        days = _days(date(2025, 1, 1), date(2025, 1, 5))
        plan = {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 0) for day in days}
        plan[days[1]] = UnforeseenError("algo nuevo")
        _window_plan(monkeypatch, plan)

        with pytest.raises(UnforeseenError):
            project_boe.project_range(FakeConnection(), date(2025, 1, 1), date(2025, 1, 5))

    def test_an_unfetched_day_is_recorded_and_the_range_goes_on(self, monkeypatch):
        """A month has Sundays with no edition by design."""
        days = _days(date(2025, 1, 1), date(2025, 1, 5))
        plan = {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 0) for day in days}
        plan[days[1]] = project_boe.WindowWithoutDocuments("no notices")
        _window_plan(monkeypatch, plan)

        summary = project_boe.project_range(
            FakeConnection(), date(2025, 1, 1), date(2025, 1, 5)
        )
        assert summary["failures"] == 1
        assert summary["windows_with_failure"] == [days[1]]
        assert summary["failure_reasons"][days[1]].startswith("WindowWithoutDocuments: ")
        assert summary["day_windows"] == 4


class TestNaturalPersonInL1IsAnAbortNeverACounter:
    """A quarantined row is still persistence, and `NaturalPersonInL1` is an `IngestError`
    that a broad `except` would swallow.
    """

    def test_it_still_raises_even_if_someone_widens_the_allowlist(self, monkeypatch):
        """`except _NOT_RECORDED: raise` only matters once someone widens `_WINDOW_FAILURES`,
        so the widening is simulated.
        """
        monkeypatch.setattr(project_boe, "_WINDOW_FAILURES", (IngestError,))
        days = _days(date(2025, 1, 1), date(2025, 1, 5))
        plan = {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 0) for day in days}
        plan[days[2]] = NaturalPersonInL1("****6112*: mask in L1")
        _window_plan(monkeypatch, plan)

        with pytest.raises(NaturalPersonInL1):
            project_boe.project_range(
                FakeConnection(), date(2025, 1, 1), date(2025, 1, 5)
            )

    def test_it_is_not_recorded_as_failure_and_leaves_no_summary_to_read(self, monkeypatch):
        """No report at all: recording it would turn the constraint into `failures: 1`."""
        days = _days(date(2025, 1, 1), date(2025, 1, 5))
        plan = {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 0) for day in days}
        plan[days[2]] = NaturalPersonInL1("****6112*: mask in L1")
        _window_plan(monkeypatch, plan)

        views = []
        with pytest.raises(NaturalPersonInL1):
            project_boe.project_range(
                FakeConnection(),
                date(2025, 1, 1),
                date(2025, 1, 5),
                on_complete=views.append,
            )
        # Stopped at the third: two were projected and two not attempted.
        assert [r.day_window for r in views] == days[:2]


class TestStructurallyNoNetwork:
    """The BOE path loads `sources.bdns` through `commands.projection`, but no `httpx` and no
    network layer.
    """

    FORBIDDEN = ("httpx", "boe_agent.network.client", "boe_agent.network", "boe_agent.sources.boe")

    def test_the_module_imports_neither_httpx_nor_the_client(self):
        """The shared scanner also catches `import socket` and `from boe_agent import network`."""
        source_code = Path(project_boe.__file__).read_text(encoding="utf-8")
        assert imported_network_names(source_code) == []

    def test_importing_the_module_loads_neither_httpx_nor_network_layer(self):
        """What Python really loads, measured in a clean interpreter."""
        import subprocess
        import sys as _sys

        code = (
            "import sys\n"
            "import boe_agent.commands.project_boe\n"
            "print(','.join(sorted(m for m in "
            f"{self.FORBIDDEN!r} if m in sys.modules)))\n"
        )
        result = subprocess.run(
            [_sys.executable, "-c", code], capture_output=True, text=True, timeout=60
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "", (
            f"network modules loaded: {result.stdout.strip()}"
        )

    def test_no_function_declares_a_client_parameter(self):
        import inspect

        for name, subject_matter in vars(project_boe).items():
            if not inspect.isfunction(subject_matter):
                continue
            parameters = inspect.signature(subject_matter).parameters
            assert "client" not in parameters, name


# ---------------------------------------------------------------------------
# the range against Postgres and the 46 notices
# ---------------------------------------------------------------------------

#: The range's three windows with their identifier shifts.
DATE_RANGE = (
    (PREVIOUS_WINDOW, 100_000),
    (MIDDLE_WINDOW, 200_000),
    (DAY_WINDOW, 0),
)
RANGE_SINCE = date.fromisoformat(PREVIOUS_WINDOW)
RANGE_UNTIL = date.fromisoformat(DAY_WINDOW)


def _load_range(conn, broken_per_window: dict | None = None) -> dict[str, list[str]]:
    """The three windows in L0, breaking `broken_per_window` formalizations in each (None =
    all). Returns the broken identifiers, collected before `_main` closes the connection.
    """
    broken_per_window = broken_per_window or {}
    broken = {}
    for day_window, shift in DATE_RANGE:
        transform = None
        if day_window in broken_per_window:
            transform = _break_formalizations(broken_per_window[day_window])
        _load_l0(
            conn, transform=transform, day_window=day_window,
            shift=shift,
        )
        if transform is not None:
            broken[day_window] = [
                _shifted(identifier, shift)
                for identifier in transform.broken
            ]
    return broken


def _break_fix_and_break_again(conn, monkeypatch, **kwargs) -> dict:
    """Broken, fixed and broken again over the same L0 rows: a reopening, as going back to an
    older parser would cause. Returns the third summary.
    """
    _load_range(conn, {DAY_WINDOW: 3})
    project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL, **kwargs)
    parse_original = notices.parse
    monkeypatch.setattr(
        project_boe.notices,
        "parse",
        lambda text, document_id: parse_original(
            text.replace("Agraciados", "Adjudicatarios"), document_id
        ),
    )
    after = project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL, **kwargs)
    assert after["resolved"] == 3

    monkeypatch.undo()
    return project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL, **kwargs)


@pytest.mark.db
class TestARealRange:
    def test_three_clean_windows_are_projected_whole(self, conn):
        _load_range(conn)
        summary = project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)

        assert summary["day_windows"] == 3
        assert summary["failures"] == 0
        assert summary["documents"] == 3 * NOTICES_OF_THE_DAY
        assert summary["formalizations"] == 3 * FORMALIZATIONS_OF_THE_DAY
        assert summary["quarantined"] == 0
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contracts WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == summary["contracts"]

    def test_the_second_pass_of_the_range_writes_nothing(self, conn):
        """L0 keeps the bytes, so projecting a month again must be safe."""
        _load_range(conn)
        project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(ingested_at) FROM contracts")
            before = cur.fetchone()

        summary = project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)

        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(ingested_at) FROM contracts")
            assert cur.fetchone() == before
        assert summary["unchanged"] == summary["contracts"]

    def test_a_day_that_was_not_fetched_is_recorded_and_range_goes_on(self, conn):
        """It adds no denominator."""
        _load_l0(conn, day_window=PREVIOUS_WINDOW, shift=100_000)
        _load_l0(conn, day_window=DAY_WINDOW, shift=0)

        summary = project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)

        assert summary["failures"] == 1
        assert summary["windows_with_failure"] == [MIDDLE_WINDOW]
        assert summary["day_windows"] == 2
        assert summary["formalizations"] == 2 * FORMALIZATIONS_OF_THE_DAY

    def test_a_backwards_range_raises(self, conn):
        with pytest.raises(ValueError):
            project_boe.project_range(conn, RANGE_UNTIL, RANGE_SINCE)


@pytest.mark.db
class TestBothGuardsOnRealPopulation:
    """The same guards against the 46 notices."""

    def test_a_wholly_quarantined_day_stops_the_range_at_first_window(self, conn):
        _load_range(conn, {PREVIOUS_WINDOW: None})

        with pytest.raises(project_boe.WholeDayQuarantined) as excinfo:
            project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)

        error = excinfo.value
        assert error.formalizations == FORMALIZATIONS_OF_THE_DAY
        assert error.quarantined == FORMALIZATIONS_OF_THE_DAY
        assert error.projected == (PREVIOUS_WINDOW,)
        assert error.not_attempted == (MIDDLE_WINDOW, DAY_WINDOW)
        assert error.whole_range_attempted is False

    def test_quarantined_day_run_alone_stops_with_its_summary_and_rows(
        self, conn, container_dsn
    ):
        """A whole day raises `WholeDayQuarantined` with its `summary` and its rows committed;
        the scheduled projection reads both.
        """
        _load_range(conn, {PREVIOUS_WINDOW: None})

        with pytest.raises(project_boe.WholeDayQuarantined) as excinfo:
            project_boe.project_range(conn, RANGE_SINCE, RANGE_SINCE)

        assert excinfo.value.whole_range_attempted is True
        assert excinfo.value.summary["contracts"] == 0
        # Committed: another connection sees them.
        another = connect_db(database_dsn(container_dsn, conn.info.dbname))
        try:
            with another.cursor() as cur:
                cur.execute(
                    "SELECT count(*) FROM contract_quarantine WHERE resolved_at IS NULL"
                )
                assert cur.fetchone()[0] == FORMALIZATIONS_OF_THE_DAY
        finally:
            another.close()

    def test_and_the_two_unattempted_windows_have_not_a_single_contract(self, conn):
        """The guard can stop writing but not undo, so the first day's quarantine stays."""
        _load_range(conn, {PREVIOUS_WINDOW: None})
        with pytest.raises(project_boe.WholeDayQuarantined):
            project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)

        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contracts")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM contract_quarantine WHERE resolved_at IS NULL")
            assert cur.fetchone()[0] == FORMALIZATIONS_OF_THE_DAY

    def test_the_range_share_stops_at_the_second_window_not_the_first(self, conn):
        """12 of 29 is 41.4 %, but one window is not judged: it stops at 24 of 58."""
        _load_range(conn, {PREVIOUS_WINDOW: 12, MIDDLE_WINDOW: 12})

        with pytest.raises(project_boe.RangeQuarantineShareExceeded) as excinfo:
            project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)

        error = excinfo.value
        assert error.projected == (PREVIOUS_WINDOW, MIDDLE_WINDOW)
        assert error.not_attempted == (DAY_WINDOW,)
        assert error.formalizations == 2 * FORMALIZATIONS_OF_THE_DAY
        assert error.quarantined == 24
        assert "24 of the 58 formalizations" in str(error)

    def test_positive_control_six_of_29_per_day_stops_nothing(self, conn):
        """20.7 % a day is under the quota, so the range reaches its report."""
        _load_range(conn, {v: 6 for v, _ in DATE_RANGE})
        summary = project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)

        assert summary["day_windows"] == 3
        assert summary["quarantined"] == 18
        assert summary["formalizations"] == 3 * FORMALIZATIONS_OF_THE_DAY


class TestDriverHandlesTheReturnedOutcome:
    """No database."""

    def test_only_reopening_counts_as_reopening(self):
        assert project_boe._count_reopened(contracts.QUARANTINE_REOPENED) == 1
        assert project_boe._count_reopened(contracts.QUARANTINE_NEW) == 0
        assert project_boe._count_reopened(contracts.QUARANTINE_REPLAY) == 0

    def test_an_outcome_unknown_to_this_driver_raises_and_names_it(self):
        """An unknown outcome is not counted as zero, and the message names it and those known."""
        with pytest.raises(AssertionError) as excinfo:
            project_boe._count_reopened("me_lo_invento")

        assert "me_lo_invento" in str(excinfo.value)
        assert contracts.QUARANTINE_REOPENED in str(excinfo.value)


@pytest.mark.db
class TestReportingIsTheThirdGuard:
    """Each quarantined record with its `document_id` and invariant."""

    def test_each_row_comes_out_with_its_document_id_and_invariant(self, conn):
        _load_range(conn, {DAY_WINDOW: 3})
        project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)

        pending = project_boe.range_quarantine(
            conn, [v for v, _ in DATE_RANGE]
        )
        assert len(pending) == 3
        for day_window, document_id, invariant, detail in pending:
            assert day_window == DAY_WINDOW
            assert document_id.startswith("BOE-B-2025-")
            assert invariant == "no_awardees"
            assert detail

    def test_the_report_covers_only_what_this_run_got_to_project(self, conn):
        """Quarantines of days this run did not look at are not reported as its own."""
        _load_range(conn, {PREVIOUS_WINDOW: None})
        with pytest.raises(project_boe.WholeDayQuarantined) as excinfo:
            project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)

        pending = project_boe.range_quarantine(conn, excinfo.value.projected)
        assert {row[0] for row in pending} == {PREVIOUS_WINDOW}

    def test_running_the_range_three_times_does_not_triple_the_report(self, conn):
        """Without the unique key `put_in_quarantine` conflicts on, each pass would add a row."""
        _load_range(conn, {DAY_WINDOW: 3})
        for _ in range(3):
            project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)

        pending = project_boe.range_quarantine(conn, [v for v, _ in DATE_RANGE])
        assert len(pending) == 3
        assert len({row[1] for row in pending}) == 3

    def test_quarantine_is_reprocessed_from_l0_without_a_single_request(
        self, conn, monkeypatch
    ):
        """Once the parser is fixed the notices are projected again from L0 with no requests,
        and the row stops being pending.
        """
        _load_range(conn, {DAY_WINDOW: 3})
        summary = project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)
        assert summary["quarantined"] == 3
        # Three new breaks and no reopening: `reopened` is a subset of `quarantined`.
        assert summary["reopened"] == 0
        broken = [row[1] for row in project_boe.range_quarantine(conn, [DAY_WINDOW])]

        parse_original = notices.parse

        def parser_that_learned_the_header(text: str, document_id: str):
            return parse_original(
                text.replace("Agraciados", "Adjudicatarios"), document_id
            )

        monkeypatch.setattr(
            project_boe.notices, "parse", parser_that_learned_the_header
        )
        second = project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)

        assert second["quarantined"] == 0
        assert second["resolved"] == 3
        assert project_boe.range_quarantine(conn, [DAY_WINDOW]) == []
        for document_id in broken:
            assert contracts.current_rows(conn, document_id)

    def test_what_was_deemed_fixed_and_breaks_again_returns_to_report(
        self, conn, monkeypatch
    ):
        """All three are named again. `ON CONFLICT DO NOTHING` would count them and leave them
        out.
        """
        broken_again = _break_fix_and_break_again(conn, monkeypatch)

        assert broken_again["quarantined"] == 3
        assert broken_again["reopened"] == 3
        pending = project_boe.range_quarantine(conn, [v for v, _ in DATE_RANGE])
        assert len({row[1] for row in pending}) == 3
        for _window, _document_id, _invariant, detail in pending:
            assert "had been resolved" in detail

    def test_the_day_line_tells_newly_broken_from_once_fixed(
        self, conn, monkeypatch, capsys
    ):
        """The reopened count goes inside the parentheses of `quarantined`, being a subset of it."""
        _break_fix_and_break_again(
            conn, monkeypatch, on_complete=project_boe._inform
        )

        line = [
            output for output in capsys.readouterr().out.splitlines()
            if output.startswith(DAY_WINDOW)
        ][-1]
        assert (
            "3 in quarantine (3 of them had already been marked resolved, "
            "0 with lots written)"
        ) in line


@pytest.mark.db
class TestRangeCommandLine:
    def _run_it(self, conn, monkeypatch, capsys, since: str, until: str):
        monkeypatch.setattr(project_boe, "open_for_writing", lambda: conn)
        monkeypatch.setattr(project_boe.sys, "argv", ["project_boe", since, until])
        code: int | str | None = 0
        try:
            project_boe._main()
        except SystemExit as exc:
            code = exc.code
        return code, capsys.readouterr()

    def test_a_clean_range_exits_zero_and_says_no_guard_stopped_it(
        self, conn, monkeypatch, capsys
    ):
        _load_range(conn)
        code, output = self._run_it(conn, monkeypatch, capsys, PREVIOUS_WINDOW, DAY_WINDOW)

        assert code == 0
        assert "no guard stopped it" in output.out
        assert output.err == ""

    def test_range_with_quarantine_under_share_exits_nonzero_naming_rows(
        self, conn, monkeypatch, capsys
    ):
        """The operator sees which document and which invariant."""
        broken = _load_range(conn, {DAY_WINDOW: 3})
        code, output = self._run_it(conn, monkeypatch, capsys, PREVIOUS_WINDOW, DAY_WINDOW)

        assert code != 0
        assert "under the quota" in str(code)
        assert "3 of the 87" in str(code)
        assert output.err.count("no_awardees") == 3
        assert output.err.count(DAY_WINDOW) == 3
        # Named, not counted.
        assert len(broken[DAY_WINDOW]) == 3
        for document_id in broken[DAY_WINDOW]:
            assert document_id in output.err

    def test_a_stopped_run_is_labelled_PARTIAL_and_says_where_to_resume(
        self, conn, monkeypatch, capsys
    ):
        _load_range(conn, {PREVIOUS_WINDOW: None})
        code, output = self._run_it(conn, monkeypatch, capsys, PREVIOUS_WINDOW, DAY_WINDOW)

        assert code != 0
        assert project_boe.WholeDayQuarantined.PARTIAL_CAPTION in output.out
        assert f"Resume from {MIDDLE_WINDOW}" in str(code)
        # The projected day's quarantine is named too.
        assert output.err.count("no_awardees") == FORMALIZATIONS_OF_THE_DAY

    def test_a_single_window_keeps_working_exactly_the_same(
        self, conn, monkeypatch, capsys
    ):
        """Two arguments are a range and one is a window."""
        _load_l0(conn)
        monkeypatch.setattr(project_boe, "open_for_writing", lambda: conn)
        monkeypatch.setattr(project_boe.sys, "argv", ["project_boe", DAY_WINDOW])
        project_boe._main()

        output = capsys.readouterr().out
        assert "formalizations" in output
        assert "contracts projected" in output
        assert "summary" not in output


class TestCommandLineUsage:
    """Arguments are checked before connecting."""

    @pytest.mark.parametrize(
        "argv",
        [
            ["project_boe"],
            ["project_boe", "2025-01-01", "2025-01-31", "extra"],
        ],
    )
    def test_neither_one_nor_two_arguments_does_nothing(self, monkeypatch, argv):
        def do_not_connect():
            raise AssertionError("must not have connected")

        monkeypatch.setattr(project_boe, "open_for_writing", do_not_connect)
        monkeypatch.setattr(project_boe.sys, "argv", argv)
        with pytest.raises(SystemExit) as excinfo:
            project_boe._main()
        assert excinfo.value.code == 2

    def test_a_day_without_hyphens_is_the_same_window(self, monkeypatch):
        """`date.fromisoformat` accepts `20250101`; the L0 window has hyphens."""
        requested = []
        monkeypatch.setattr(project_boe, "open_for_writing", lambda: FakeConnection())
        monkeypatch.setattr(project_boe, "_main_one_window",
                            lambda conn, day_window: requested.append(day_window))
        monkeypatch.setattr(project_boe.sys, "argv", ["project_boe", "20250101"])
        project_boe._main()
        assert requested == ["2025-01-01"]

    def test_the_usage_names_both_forms(self, monkeypatch, capsys):
        def do_not_connect():
            raise AssertionError("must not have connected")

        monkeypatch.setattr(project_boe, "open_for_writing", do_not_connect)
        monkeypatch.setattr(project_boe.sys, "argv", ["project_boe"])
        with pytest.raises(SystemExit):
            project_boe._main()
        assert "YYYY-MM-DD [YYYY-MM-DD]" in capsys.readouterr().err


def _earlier_parser(monkeypatch) -> None:
    """Parser `anuncios_l1/3`: the same contracts without the four `<analysis>` fields."""
    parse_current = notices.parse

    def parse_v3(text: str, document_id: str):
        output = parse_current(text, document_id)
        if not isinstance(output, list):
            return output
        return [
            c._replace(
                procedure_code=None, procedure_raw=None,
                contract_type_code=None, contract_type_raw=None,
                row_hash=notices._row_hash(tuple(c)[:10]),
            )
            for c in output
        ]

    monkeypatch.setattr(project_boe.notices, "parse", parse_v3)
    monkeypatch.setattr(notices, "PARSER_VERSION", "anuncios_l1/3")


@pytest.mark.db
class TestParserChangeComesOutReparsed:
    """Projecting again under a new `PARSER_VERSION` rewrites every current contract, which
    must be reported as reparsed and not as corrected.
    """

    def test_the_new_parser_pass_is_reparsed_and_the_next_unchanged(
        self, conn, monkeypatch
    ):
        _load_l0(conn)
        _earlier_parser(monkeypatch)
        first = project_boe.project_window(conn, DAY_WINDOW)
        monkeypatch.undo()

        second = project_boe.project_window(conn, DAY_WINDOW)
        third = project_boe.project_window(conn, DAY_WINDOW)

        assert first.contracts == second.contracts == 30
        assert (second.reparsed, second.unchanged) == (30, 0)
        assert (third.reparsed, third.unchanged) == (0, 30)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT parser_version, count(*) FROM contracts"
                " WHERE valid_to IS NULL GROUP BY 1"
            )
            assert cur.fetchall() == [(notices.PARSER_VERSION, 30)]
            cur.execute("SELECT count(*) FROM contracts WHERE valid_to IS NOT NULL")
            assert cur.fetchone()[0] == 30

    def test_a_notice_the_source_corrected_is_not_counted_as_reparsed(
        self, conn, monkeypatch
    ):
        _load_l0(conn)
        _earlier_parser(monkeypatch)
        project_boe.project_window(conn, DAY_WINDOW)
        monkeypatch.undo()
        # The BOE publishes another version of one notice.
        path = "tests/fixtures/boe/notices/BOE-B-2025-8960.xml"
        text = open(path, encoding="utf-8").read()
        assert "Medios Personales" in text
        assert docs.save_document(
            conn, source=docs.SOURCE_BOE, endpoint=docs.NOTICE_ENDPOINT,
            day_window=DAY_WINDOW, document_id="BOE-B-2025-8960",
            content=text.replace("Medios Personales", "Medios Humanos"),
            source_url="https://www.boe.es/diario_boe/xml.php?id=BOE-B-2025-8960",
        ) == "modified"

        second = project_boe.project_window(conn, DAY_WINDOW)

        # 29 reparsed and one that is neither.
        assert (second.contracts, second.reparsed, second.unchanged) == (30, 29, 0)


class TestReparsedOnesAreReported:
    """No database: the two report lines and the range summary."""

    def _result(self) -> project_boe.Result:
        return project_boe.Result(
            day_window=DAY_WINDOW, documents=46, formalizations=29, without_award=17,
            contracts=30, unchanged=0, quarantined=0, reparsed=30,
        )

    def test_the_day_line_names_them_inside_the_parentheses(self, capsys):
        # A subset of `contracts`, so inside the same parentheses.
        project_boe._inform(self._result())
        assert "30 contracts (0 unchanged, 30 reparsed)" in capsys.readouterr().out

    def test_a_single_window_line_names_them(self, monkeypatch, capsys):
        monkeypatch.setattr(
            project_boe, "project_window", lambda conn, day_window: self._result()
        )
        project_boe._main_one_window(None, DAY_WINDOW)
        assert (
            f"{DAY_WINDOW}: 30 contracts projected (0 unchanged, 30 reparsed)"
            in capsys.readouterr().out
        )

    def test_a_single_window_leaves_its_window_projection(self, monkeypatch):
        monkeypatch.setattr(
            project_boe, "project_window", lambda conn, day_window: self._result()
        )
        with captured() as events:
            project_boe._main_one_window(None, DAY_WINDOW)
        [day_window] = events.named("projection.window")
        assert day_window["day_window"] == DAY_WINDOW and day_window["contracts"] == 30
        assert day_window["source"] == "boe"

    def test_a_single_source_empty_window_leaves_an_empty_projection(self, monkeypatch):
        def emptied(conn, day_window):
            raise project_boe.SourceEmptiedWindow(day_window, "no_5a")

        monkeypatch.setattr(project_boe, "project_window", emptied)
        with captured() as events:
            project_boe._main_one_window(None, DAY_WINDOW)
        [event] = events.named("projection.empty")
        assert event["day_window"] == DAY_WINDOW and event["outcome"] == "no_5a"
        assert events.named("projection.window") == []

    def test_the_range_summary_adds_them_up(self, monkeypatch):
        _window_plan(
            monkeypatch,
            {
                "2025-01-01": project_boe.Result(
                    day_window="2025-01-01", documents=5, formalizations=5,
                    without_award=0, contracts=5, unchanged=0, quarantined=0,
                    reparsed=5),
                "2025-01-02": project_boe.Result(
                    day_window="2025-01-02", documents=3, formalizations=3,
                    without_award=0, contracts=3, unchanged=0, quarantined=0,
                    reparsed=3),
            },
        )
        summary = project_boe.project_range(
            FakeConnection(), date(2025, 1, 1), date(2025, 1, 2)
        )
        assert summary["reparsed"] == 8


@pytest.mark.db
class TestParserChangeOnAStillBrokenNotice:
    """A notice the old and the new parser both reject keeps two pending rows, since the
    grain carries `parser_version`. The data stays; the report must name it once and
    `v_coverage` must count it once.
    """

    def _two_passes(self, conn, monkeypatch):
        def break_it(identifier, text):
            if identifier == "BOE-B-2025-8960":
                return text.replace("Adjudicatarios", "Agraciados")
            return text

        _load_l0(conn, transform=break_it)
        monkeypatch.setattr(notices, "PARSER_VERSION", "anuncios_l1/3")
        first = project_boe.project_window(conn, DAY_WINDOW)
        monkeypatch.undo()
        second = project_boe.project_window(conn, DAY_WINDOW)
        return first, second

    def test_both_rows_are_kept_pending(self, conn, monkeypatch):
        # The data is untouched: no row is closed.
        first, second = self._two_passes(conn, monkeypatch)
        assert (first.quarantined, second.quarantined) == (1, 1)
        assert (first.reopened, second.reopened) == (0, 0)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT document_id, parser_version, resolved_at FROM contract_quarantine"
                " ORDER BY parser_version"
            )
            assert cur.fetchall() == [
                ("BOE-B-2025-8960", "anuncios_l1/3", None),
                ("BOE-B-2025-8960", notices.PARSER_VERSION, None),
            ]

    def test_v_coverage_counts_the_notice_once(self, conn, monkeypatch):
        # 28 notices with a current contract and 1 in quarantine make the 29.
        self._two_passes(conn, monkeypatch)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT numerator, denominator FROM v_coverage"
                " WHERE ledger = 'contracts' AND figure = 'quarantine'"
                "   AND day_window IS NULL"
            )
            assert cur.fetchall() == [(Decimal("1"), Decimal("29"))]

    def test_the_report_names_the_notice_once(self, conn, monkeypatch):
        # The latest version's detail is shown.
        self._two_passes(conn, monkeypatch)
        assert [row[0] for row in contracts.quarantine_pending(conn, DAY_WINDOW)] == [
            "BOE-B-2025-8960",
        ]
        assert [row[1] for row in project_boe.range_quarantine(conn, [DAY_WINDOW])] == [
            "BOE-B-2025-8960",
        ]


#: Swapping one mode for the other makes `notices.parse` raise `NotAFormalization`.
FORMALIZATION_NOTICE_MODE = '<modalidad codigo="F">Formalización contrato</modalidad>'
TENDER_NOTICE_MODE = '<modalidad codigo="L">Licitación</modalidad>'


def _changed_fixture(identifier: str, old_value: str, new_value: str) -> str:
    """The fixture of `identifier` with `old_value` replaced; fails if nothing changes."""
    changed = _make_fixture(identifier).replace(old_value, new_value)
    assert changed != _make_fixture(identifier), f"the fixture no longer has {old_value!r}"
    return changed


def _as_tender(identifier: str) -> str:
    return _changed_fixture(identifier, FORMALIZATION_NOTICE_MODE, TENDER_NOTICE_MODE)


@pytest.mark.db
class TestQuarantineOfANonAwardingNoticeCloses:
    """A quarantined notice whose latest L0 observation is a tender: the row is no longer
    true, so this pass closes its current contracts and then the row.
    """

    BROKEN = "BOE-B-2025-8960"

    def _quarantined_then_tender(self, conn):
        def break_it(identifier, text):
            if identifier == self.BROKEN:
                return text.replace("Adjudicatarios", "Agraciados")
            return text

        _load_l0(conn, transform=break_it)
        first = project_boe.project_window(conn, DAY_WINDOW)

        _save_notice(conn, self.BROKEN, _as_tender(self.BROKEN))
        second = project_boe.project_window(conn, DAY_WINDOW)
        return first, second

    def test_with_current_contracts_it_withdraws_them_and_closes_the_row(self, conn):
        # Written, then quarantined by a later reading, and now read as a tender.
        _load_l0(conn)
        project_boe.project_window(conn, DAY_WINDOW)
        _save_notice(
            conn, self.BROKEN, _changed_fixture(self.BROKEN, "Adjudicatarios", "Agraciados")
        )
        in_quarantine = project_boe.project_window(conn, DAY_WINDOW)
        assert in_quarantine.quarantined == 1
        current_before = contracts.current_rows(conn, self.BROKEN)
        assert current_before != []

        _save_notice(conn, self.BROKEN, _as_tender(self.BROKEN))
        tender = project_boe.project_window(conn, DAY_WINDOW)

        assert (tender.withdrawn, tender.resolved) == (len(current_before), 1)
        assert contracts.current_rows(conn, self.BROKEN) == []
        assert contracts.quarantine_pending(conn, DAY_WINDOW) == []

    def test_the_pending_row_closes_and_counts_as_resolved(self, conn):
        first, second = self._quarantined_then_tender(conn)

        assert (first.formalizations, first.quarantined) == (FORMALIZATIONS_OF_THE_DAY, 1)
        assert (second.formalizations, second.quarantined) == (FORMALIZATIONS_OF_THE_DAY - 1, 0)
        assert second.resolved == 1
        assert contracts.quarantine_pending(conn, DAY_WINDOW) == []
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM contract_quarantine"
                " WHERE document_id = %s AND resolved_at IS NOT NULL",
                (self.BROKEN,),
            )
            assert cur.fetchone() == (1,)

    def test_v_coverage_stops_counting_it(self, conn):
        # 28 formalizations with a current contract and none quarantined.
        self._quarantined_then_tender(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT numerator, denominator FROM v_coverage"
                " WHERE ledger = 'contracts' AND figure = 'quarantine'"
                "   AND day_window IS NULL"
            )
            assert cur.fetchall() == [(Decimal("0"), Decimal("28"))]

    def test_one_more_pass_writes_nothing(self, conn):
        # Only what was pending at the start is closed: the day's tenders cost no UPDATE.
        self._quarantined_then_tender(conn)
        noted = _RecordingConnection(conn)

        third = project_boe.project_window(noted, DAY_WINDOW)

        assert third.resolved == 0
        assert noted.writes() == []


@pytest.mark.db
class TestNoticeThatNoLongerAwardsWithdrawsItsContracts:
    """A written notice now read as a tender brings no lot, so its current contracts are
    closed and counted in `withdrawn`.
    """

    WRITTEN = "BOE-B-2025-8960"

    def _written_then_tender(self, conn):
        _load_l0(conn)
        project_boe.project_window(conn, DAY_WINDOW)
        current_before = contracts.current_rows(conn, self.WRITTEN)
        assert current_before != []

        _save_notice(conn, self.WRITTEN, _as_tender(self.WRITTEN))
        tender = project_boe.project_window(conn, DAY_WINDOW)
        return current_before, tender

    def test_its_contracts_close_and_count_as_withdrawn(self, conn):
        current_before, tender = self._written_then_tender(conn)

        assert (tender.withdrawn, tender.replaced) == (len(current_before), 0)
        assert contracts.current_rows(conn, self.WRITTEN) == []
        # Closing sets `valid_to`, and no other notice was touched.
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT document_id FROM contracts WHERE valid_to IS NOT NULL")
            assert cur.fetchall() == [(self.WRITTEN,)]
            cur.execute(
                "SELECT count(*) FROM contracts WHERE document_id = %s", (self.WRITTEN,)
            )
            assert cur.fetchone() == (len(current_before),)

    def test_if_it_awards_again_its_contracts_return(self, conn):
        # A later formalization reading writes them again as new versions.
        current_before, _ = self._written_then_tender(conn)

        _save_notice(conn, self.WRITTEN, _make_fixture(self.WRITTEN))
        back_again = project_boe.project_window(conn, DAY_WINDOW)

        assert back_again.withdrawn == 0
        assert contracts.current_rows(conn, self.WRITTEN) == current_before


#: Readings that are not a formalization and do not deny the award either. `Otros` is
#: the BOE's catch-all.
READINGS_THAT_DO_NOT_SAY_NO_AWARD = [
    pytest.param("", id="no_label"),
    pytest.param('<modalidad codigo="F"></modalidad>', id="empty"),
    pytest.param('<modalidad codigo="A">Adjudicación</modalidad>', id="award"),
    pytest.param('<modalidad codigo="O">Otros</modalidad>', id="other"),
]


@pytest.mark.db
class TestReadingThatDoesNotDenyTheAwardClosesNothing:
    """With the mode label missing, empty, unknown or `Otros`, `parse` raises
    `NotAFormalization` without denying the award: contracts stay current and pending
    rows stay pending.
    """

    NOTICE = "BOE-B-2025-8960"

    @pytest.mark.parametrize("label", READINGS_THAT_DO_NOT_SAY_NO_AWARD)
    def test_its_contracts_stay_current(self, conn, label):
        _load_l0(conn)
        project_boe.project_window(conn, DAY_WINDOW)
        current_before = contracts.current_rows(conn, self.NOTICE)
        assert current_before != []

        _save_notice(
            conn, self.NOTICE,
            _changed_fixture(self.NOTICE, FORMALIZATION_NOTICE_MODE, label),
        )
        result = project_boe.project_window(conn, DAY_WINDOW)

        assert result.without_award == NOTICES_OF_THE_DAY - FORMALIZATIONS_OF_THE_DAY + 1
        assert result.withdrawn == 0
        assert contracts.current_rows(conn, self.NOTICE) == current_before

    @pytest.mark.parametrize("label", READINGS_THAT_DO_NOT_SAY_NO_AWARD)
    def test_its_quarantine_row_stays_pending(self, conn, label):
        def break_it(identifier, text):
            if identifier == self.NOTICE:
                return text.replace("Adjudicatarios", "Agraciados")
            return text

        _load_l0(conn, transform=break_it)
        project_boe.project_window(conn, DAY_WINDOW)

        _save_notice(
            conn, self.NOTICE,
            _changed_fixture(self.NOTICE, FORMALIZATION_NOTICE_MODE, label),
        )
        result = project_boe.project_window(conn, DAY_WINDOW)

        assert result.resolved == 0
        assert [row[0] for row in contracts.quarantine_pending(conn, DAY_WINDOW)] == [
            self.NOTICE
        ]


# ---------------------------------------------------------------------------
# an amount of 0.00 is stored, and a rejected lot does not sink the window
# ---------------------------------------------------------------------------


def _save_notice(conn, identifier: str, text: str, day_window: str = DAY_WINDOW) -> None:
    docs.save_document(
        conn, source=docs.SOURCE_BOE, endpoint=docs.NOTICE_ENDPOINT,
        day_window=day_window, document_id=identifier, content=text,
        source_url=f"https://www.boe.es/diario_boe/xml.php?id={identifier}",
    )


def _make_fixture(identifier: str) -> str:
    return open(
        f"tests/fixtures/boe/notices/{identifier}.xml", encoding="utf-8"
    ).read()


def _with_third_lot(text: str) -> str:
    """Adds a third lot to BOE-B-2025-8986, the only fixture with two, by copying each `Lote
    2` block of sections 10 to 13, so that lots 1 and 3 can survive a rejected lot 2.
    """
    lines = text.split("\n")
    output: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        output.append(line)
        i += 1
        if not re.match(r"^\s*<dt>\d+\.2\) Lote 2: </dt>$", line):
            continue
        indentation = len(line) - len(line.lstrip())
        block = []
        while True:
            present = lines[i]
            block.append(present)
            i += 1
            closes = len(present) - len(present.lstrip()) == indentation
            if closes and present.lstrip().startswith(("</dd>", "<dd>")) and present.rstrip().endswith("</dd>"):
                break
        output.extend(block)
        copy = [line, *block]
        copy = [re.sub(r"(\d+)\.2\) Lote 2", r"\1.3) Lote 3", c) for c in copy]
        copy = [re.sub(r"(\d+)\.2\.(\d+\))", r"\1.3.\2", c) for c in copy]
        output.extend(copy)
    return "\n".join(output)


def _reject_the_lot(monkeypatch, document_id: str, lot: str) -> list[tuple]:
    """Makes the real database reject that lot through a negative amount. Returns the list
    of rejections.
    """
    real = contracts.save_contract
    rejected: list[tuple] = []

    def save(conn, contract, **kwargs):
        if (contract.document_id, contract.lot) == (document_id, lot):
            rejected.append((contract.document_id, contract.lot))
            contract = contract._replace(award_amount=Decimal("-1"))
        return real(conn, contract, **kwargs)

    monkeypatch.setattr(contracts, "save_contract", save)
    return rejected


THREE_LOT_NOTICE = "BOE-B-2025-8986"


def _three_notices_with_one_of_three_lots(conn) -> None:
    """A one-lot notice, the three-lot one and another one-lot, in identifier order."""
    _save_notice(conn, "BOE-B-2025-8983", _make_fixture("BOE-B-2025-8983"))
    _save_notice(
        conn, THREE_LOT_NOTICE, _with_third_lot(_make_fixture(THREE_LOT_NOTICE))
    )
    _save_notice(conn, "BOE-B-2025-8987", _make_fixture("BOE-B-2025-8987"))


class TestThreeLotFixture:
    def test_the_synthetic_fixture_has_lots_1_2_and_3(self):
        output = notices.parse(
            _with_third_lot(_make_fixture(THREE_LOT_NOTICE)), THREE_LOT_NOTICE
        )
        assert [c.lot for c in output] == ["1", "2", "3"]


@pytest.mark.db
class TestZeroAmountIsProjectedAsIs:
    def test_a_lot_at_zero_point_zero_zero_is_a_contract_at_zero(self, conn):
        text = _make_fixture("BOE-B-2025-8960")
        assert "<dd>4.526,60 euros.</dd>" in text
        # Only the selected offer (13.1).
        _save_notice(
            conn, "BOE-B-2025-8960",
            text.replace("<dd>4.526,60 euros.</dd>", "<dd>0,00 euros.</dd>", 1),
        )
        r = project_boe.project_window(conn, DAY_WINDOW)
        assert (r.contracts, r.quarantined) == (1, 0)
        assert [f[4] for f in contracts.current_rows(conn, "BOE-B-2025-8960")] == [
            Decimal("0.00")
        ]
        assert contracts.quarantine_pending(conn, DAY_WINDOW) == []


@pytest.mark.db
class TestLotRejectedByDatabaseDoesNotDropTheWindow:
    def test_other_lots_are_written_and_the_notice_is_quarantined_once(
        self, conn, monkeypatch
    ):
        _three_notices_with_one_of_three_lots(conn)
        rejected = _reject_the_lot(monkeypatch, THREE_LOT_NOTICE, "2")

        r = project_boe.project_window(conn, DAY_WINDOW)

        assert rejected == [(THREE_LOT_NOTICE, "2")]
        assert (r.formalizations, r.quarantined, r.resolved) == (3, 1, 0)
        # 1 + lots 1 and 3 + 1: lot 2 does not count.
        assert r.contracts == 4
        with conn.cursor() as cur:
            cur.execute(
                "SELECT document_id, lot FROM contracts WHERE valid_to IS NULL"
                " ORDER BY document_id, lot"
            )
            assert cur.fetchall() == [
                ("BOE-B-2025-8983", "001"),
                (THREE_LOT_NOTICE, "1"),
                (THREE_LOT_NOTICE, "3"),
                ("BOE-B-2025-8987", None),
            ]
            cur.execute(
                "SELECT document_id, invariant, detail, partial, resolved_at"
                " FROM contract_quarantine"
            )
            (row,) = cur.fetchall()
        assert row[0] == THREE_LOT_NOTICE
        assert row[1] == "inconsistent_contract"
        assert "lot 2: contracts_amount_not_negative" in row[2]
        assert "lot 1" not in row[2] and "lot 3" not in row[2]
        assert row[3] is None and row[4] is None

    def test_two_rejected_lots_go_in_a_single_detail(self, conn, monkeypatch):
        _three_notices_with_one_of_three_lots(conn)
        real = contracts.save_contract

        def save(conn, contract, **kwargs):
            if contract.document_id == THREE_LOT_NOTICE and contract.lot in ("1", "3"):
                contract = contract._replace(award_amount=Decimal("-1"))
            return real(conn, contract, **kwargs)

        monkeypatch.setattr(contracts, "save_contract", save)
        r = project_boe.project_window(conn, DAY_WINDOW)

        assert (r.quarantined, r.contracts) == (1, 3)
        with conn.cursor() as cur:
            cur.execute("SELECT detail FROM contract_quarantine")
            (detail,) = [f[0] for f in cur.fetchall()]
        assert detail == (
            "lot 1: contracts_amount_not_negative; lot 3: contracts_amount_not_negative"
        )

    def test_running_it_twice_leaves_a_single_pending_row(self, conn, monkeypatch):
        _three_notices_with_one_of_three_lots(conn)
        _reject_the_lot(monkeypatch, THREE_LOT_NOTICE, "2")

        first = project_boe.project_window(conn, DAY_WINDOW)
        second = project_boe.project_window(conn, DAY_WINDOW)

        assert (first.quarantined, second.quarantined) == (1, 1)
        assert (first.reopened, second.reopened) == (0, 0)
        assert (first.resolved, second.resolved) == (0, 0)
        # What was written comes out unchanged and lot 2 stays out.
        assert (second.contracts, second.unchanged) == (4, 4)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM contract_quarantine WHERE resolved_at IS NULL"
            )
            assert cur.fetchone()[0] == 1
        assert [f[0] for f in contracts.quarantine_pending(conn, DAY_WINDOW)] == [
            THREE_LOT_NOTICE
        ]

    def test_a_notice_with_a_rejected_lot_is_not_deemed_resolved(
        self, conn, monkeypatch
    ):
        # First pass: the parser fails. Second: it reads the notice and the database rejects a
        # lot. The old row stays pending.
        _save_notice(conn, "BOE-B-2025-8983", _make_fixture("BOE-B-2025-8983"))
        good = _with_third_lot(_make_fixture(THREE_LOT_NOTICE))
        _save_notice(
            conn, THREE_LOT_NOTICE, good.replace("Adjudicatarios", "Agraciados")
        )
        first = project_boe.project_window(conn, DAY_WINDOW)
        assert first.quarantined == 1
        _save_notice(conn, THREE_LOT_NOTICE, good)
        _reject_the_lot(monkeypatch, THREE_LOT_NOTICE, "2")

        second = project_boe.project_window(conn, DAY_WINDOW)

        assert (second.quarantined, second.resolved) == (1, 0)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT invariant FROM contract_quarantine WHERE resolved_at IS NULL"
                " ORDER BY id"
            )
            assert [f[0] for f in cur.fetchall()] == [
                "no_awardees", "inconsistent_contract",
            ]


# ---------------------------------------------------------------------------
# one current contract per notice, lot and awardee
# ---------------------------------------------------------------------------

#: A real framework agreement: 5 lots, 35 awardees, 7 in lot 1. Its names are made up,
#: so rows are matched by NIF.
FRAMEWORK_AGREEMENT = "BOE-B-2025-2696"
AGREEMENT_AWARDEES = 35


class _RecordingCursor:
    """A cursor that records each statement."""

    def __init__(self, cur, statements: list[str]):
        self._cur = cur
        self._statements = statements

    def execute(self, query, parameters=None, **kwargs):
        self._statements.append(str(query))
        return self._cur.execute(query, parameters, **kwargs)

    def executemany(self, query, parameters, **kwargs):
        self._statements.append(str(query))
        return self._cur.executemany(query, parameters, **kwargs)

    def __getattr__(self, name):
        return getattr(self._cur, name)

    def __enter__(self):
        self._cur.__enter__()
        return self

    def __exit__(self, *raised):
        return self._cur.__exit__(*raised)


_LINE_COMMENT = re.compile(r"--[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_WRITE_VERB = re.compile(r"\b(INSERT|UPDATE|DELETE)\b", re.I)


def _without_comments(statement: str) -> str:
    return _LINE_COMMENT.sub(" ", _BLOCK_COMMENT.sub(" ", statement))


class _RecordingConnection:
    """A connection that records each statement, because an `UPDATE` matching no row leaves
    no trace in the table.
    """

    def __init__(self, conn):
        self._conn = conn
        self.statements: list[str] = []

    def cursor(self, *args, **kwargs):
        return _RecordingCursor(self._conn.cursor(*args, **kwargs), self.statements)

    def execute(self, query, parameters=None, **kwargs):
        self.statements.append(str(query))
        return self._conn.execute(query, parameters, **kwargs)

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def writes(self) -> list[str]:
        """Statements with `INSERT`, `UPDATE` or `DELETE` anywhere outside comments, so a write
        behind a comment or a `WITH` counts. It errs towards counting, which fails a test.
        """
        return [s for s in self.statements if _WRITE_VERB.search(_without_comments(s))]


def _rehashed(contract: notices.Contract, **changes) -> notices.Contract:
    """The contract with `changes` and the `row_hash` the parser would give it."""
    changed = contract._replace(**changes)
    return changed._replace(row_hash=notices._row_hash(tuple(changed)[:-1]))


def _reread(monkeypatch, swap) -> None:
    """The next pass reads `FRAMEWORK_AGREEMENT` with `swap(contracts)` applied to what the
    parser returns.
    """
    real = notices.parse

    def parse(text, document_id):
        output = real(text, document_id)
        if document_id != FRAMEWORK_AGREEMENT or isinstance(output, notices.QuarantinedContract):
            return output
        return swap(output)

    monkeypatch.setattr(notices, "parse", parse)


def _agreement_current(conn) -> list[tuple[str, str]]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT lot, awardee_nif FROM contracts"
            " WHERE document_id = %s AND valid_to IS NULL ORDER BY lot, awardee_nif",
            (FRAMEWORK_AGREEMENT,),
        )
        return cur.fetchall()


def _agreement_closed(conn) -> list[tuple[str, str]]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT lot, awardee_nif FROM contracts"
            " WHERE document_id = %s AND valid_to IS NOT NULL ORDER BY lot, awardee_nif",
            (FRAMEWORK_AGREEMENT,),
        )
        return cur.fetchall()


def _projected_agreement(conn) -> project_boe.Result:
    _save_notice(conn, FRAMEWORK_AGREEMENT, _make_fixture(FRAMEWORK_AGREEMENT))
    return project_boe.project_window(conn, DAY_WINDOW)


class TestTheWriteDetector:
    """Several tests assert `writes() == []`, which a blind detector would pass."""

    @staticmethod
    def _writes(*statements: str) -> list[str]:
        connection = _RecordingConnection(None)
        connection.statements.extend(statements)
        return connection.writes()

    @pytest.mark.parametrize(
        "statement",
        [
            pytest.param("UPDATE contracts SET valid_to = now()", id="first_word"),
            pytest.param("insert into contracts (a) values (1)", id="lower_case"),
            pytest.param("DELETE FROM contracts", id="delete"),
            pytest.param(
                "WITH x AS (UPDATE contracts SET valid_to = now() RETURNING 1) SELECT * FROM x",
                id="inside_a_with",
            ),
            pytest.param("-- note\nUPDATE contracts SET valid_to = now()", id="after_a_comment"),
            pytest.param("/* note */ DELETE FROM contracts", id="after_a_block_comment"),
        ],
    )
    def test_a_write_is_seen_wherever_it_is(self, statement):
        assert self._writes(statement) == [statement]

    @pytest.mark.parametrize(
        "statement",
        [
            pytest.param("SELECT 1 -- UPDATE", id="verb_in_a_comment"),
            pytest.param("SELECT 1 /* DELETE FROM contracts */", id="verb_in_a_block_comment"),
            pytest.param("SELECT updated_at FROM t", id="verb_inside_a_word"),
            pytest.param("SELECT * FROM contracts", id="a_read"),
        ],
    )
    def test_a_read_is_not_counted(self, statement):
        assert self._writes(statement) == []


@pytest.mark.db
class TestFrameworkAgreementEntersWhole:
    def test_the_35_awardees_remain_current(self, conn):
        r = _projected_agreement(conn)

        assert (r.formalizations, r.contracts, r.unchanged, r.quarantined) == (
            1, AGREEMENT_AWARDEES, 0, 0,
        )
        assert (r.withdrawn, r.replaced) == (0, 0)
        current_rows = _agreement_current(conn)
        assert len(current_rows) == AGREEMENT_AWARDEES
        assert sum(1 for lot, _ in current_rows if lot == "1") == 7
        assert _agreement_closed(conn) == []

    def test_reprojecting_it_writes_nothing(self, conn):
        _projected_agreement(conn)
        noted = _RecordingConnection(conn)

        r = project_boe.project_window(noted, DAY_WINDOW)

        assert (r.contracts, r.unchanged) == (
            AGREEMENT_AWARDEES, AGREEMENT_AWARDEES,
        )
        assert (r.withdrawn, r.replaced) == (0, 0)
        # Not even the closing of absent rows, sent only when there is something to close.
        assert noted.writes() == []
        assert len(_agreement_current(conn)) == AGREEMENT_AWARDEES
        assert _agreement_closed(conn) == []


@pytest.mark.db
class TestRepeatedKeyInANotice:
    """Two rows with the same key in a lot would swap places on each run, so the whole notice
    is quarantined before anything is written.
    """

    def _repeated(self, notice_contracts):
        first = notice_contracts[0]
        # The same NIF in lower case: the key is `upper(nif)`.
        return [
            *notice_contracts,
            _rehashed(first, awardee_nif=first.awardee_nif.lower()),
        ]

    def test_it_is_quarantined_without_awardees_naming_the_key(self, conn, monkeypatch):
        _reread(monkeypatch, self._repeated)

        r = _projected_agreement(conn)

        assert (r.formalizations, r.quarantined, r.contracts) == (1, 1, 0)
        ((document_id, invariant, detail),) = contracts.quarantine_pending(conn, DAY_WINDOW)
        assert (document_id, invariant) == (FRAMEWORK_AGREEMENT, "no_awardees")
        assert "A47329180" in detail
        assert "lot 1" in detail

    def test_it_writes_no_contract(self, conn, monkeypatch):
        _reread(monkeypatch, self._repeated)
        _projected_agreement(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contracts")
            assert cur.fetchone()[0] == 0

    def test_and_it_does_not_close_what_was_already_there(self, conn, monkeypatch):
        _projected_agreement(conn)
        _reread(monkeypatch, self._repeated)

        r = project_boe.project_window(conn, DAY_WINDOW)

        assert (r.quarantined, r.contracts, r.withdrawn) == (1, 0, 0)
        assert len(_agreement_current(conn)) == AGREEMENT_AWARDEES

    def test_the_same_key_in_two_lots_is_not_a_repeat(self, conn):
        # A47329180 wins all five lots of 2696 and the notice goes in whole.
        r = _projected_agreement(conn)
        assert r.quarantined == 0
        assert [lot for lot, nif in _agreement_current(conn) if nif == "A47329180"] == [
            "1", "2", "3", "4", "5",
        ]


@pytest.mark.db
class TestGuardUsesTheDatabaseKey:
    """The key is that of `awardee_key`: the name when the NIF is missing or masked."""

    @staticmethod
    def _without_nif_twice(cs):
        # Lot 1's first awardee, with no NIF and repeated: the key is the name.
        first = _rehashed(cs[0], awardee_nif=None)
        return [first, *cs[1:], first]

    @staticmethod
    def _masked_twice(cs):
        # A mask is not a key, so two masked NIFs on one name are one awardee.
        first = cs[0]
        return [
            _rehashed(first, awardee_nif="****6603*"),
            *cs[1:],
            _rehashed(first, awardee_nif="****1945*"),
        ]

    @pytest.mark.parametrize("swap", ["_without_nif_twice", "_masked_twice"])
    def test_it_is_quarantined_naming_the_name_and_writes_nothing(
        self, conn, monkeypatch, swap
    ):
        name = notices.parse(_make_fixture(FRAMEWORK_AGREEMENT), FRAMEWORK_AGREEMENT)[0].awardee_raw
        _reread(monkeypatch, getattr(self, swap))

        r = _projected_agreement(conn)

        assert (r.formalizations, r.quarantined, r.contracts) == (1, 1, 0)
        ((document_id, invariant, detail),) = contracts.quarantine_pending(conn, DAY_WINDOW)
        assert (document_id, invariant) == (FRAMEWORK_AGREEMENT, "no_awardees")
        assert f"lot 1: repeated awardee key {name!r}" in detail
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contracts")
            assert cur.fetchone()[0] == 0

    def test_two_awardees_without_nif_and_different_names_are_not_a_repeat(
        self, conn, monkeypatch
    ):
        # No NIF and two names: two keys.
        def without_nif(cs):
            return [_rehashed(c, awardee_nif=None) for c in cs[:2]] + list(cs[2:])

        _reread(monkeypatch, without_nif)

        r = _projected_agreement(conn)

        assert (r.quarantined, r.contracts) == (0, AGREEMENT_AWARDEES)
        assert len(_agreement_current(conn)) == AGREEMENT_AWARDEES


#: A contract with no lots and two awardees, each entry with 2,017,174.00 euros.
SHARED_CONTRACT = "BOE-B-2025-385"
SHARED_CONTRACT_AMOUNT = Decimal("2017174.00")


@pytest.mark.db
class TestNoLotContractWithTwoAwardeesCountsOnce:
    """One lot with two awardees, whose money counts once by `lot_amount` and
    `represents_lot`.
    """

    def _projected(self, conn) -> project_boe.Result:
        _save_notice(conn, SHARED_CONTRACT, _make_fixture(SHARED_CONTRACT))
        return project_boe.project_window(conn, DAY_WINDOW)

    def test_a_lot_with_two_awardees_and_one_representative(self, conn):
        r = self._projected(conn)

        assert (r.formalizations, r.contracts, r.quarantined) == (1, 2, 0)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT awardee_nif, lot, lot_awardees, lot_amount,"
                "       represents_lot"
                "  FROM v_award WHERE document_id = %s ORDER BY awardee_nif",
                (SHARED_CONTRACT,),
            )
            rows = cur.fetchall()
        assert [f[:4] for f in rows] == [
            ("A81608077", "1", 2, SHARED_CONTRACT_AMOUNT),
            ("B78891421", "1", 2, SHARED_CONTRACT_AMOUNT),
        ]
        assert sum(1 for f in rows if f[4]) == 1

    def test_the_v_coverage_total_counts_it_once(self, conn):
        # The only notice: the total is its amount, once, all of it shared-lot money.
        self._projected(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT numerator, denominator FROM v_coverage"
                " WHERE ledger = 'contracts' AND figure = 'money in shared lots'"
            )
            assert cur.fetchall() == [
                (SHARED_CONTRACT_AMOUNT, SHARED_CONTRACT_AMOUNT),
            ]


@pytest.mark.db
class TestWhatTheNoticeNoLongerCarriesIsClosed:
    """First pass: 35 current. Second: the BOE corrects the notice."""

    def test_an_awardee_that_vanishes_from_its_lot_is_closed(self, conn, monkeypatch):
        _projected_agreement(conn)
        _reread(
            monkeypatch,
            lambda cs: [c for c in cs if (c.lot, c.awardee_nif) != ("1", "B50629187")],
        )

        r = project_boe.project_window(conn, DAY_WINDOW)

        assert (r.withdrawn, r.replaced) == (1, 0)
        assert (r.contracts, r.unchanged) == (34, 34)
        assert _agreement_closed(conn) == [("1", "B50629187")]
        assert len(_agreement_current(conn)) == 34
        # Closed, not deleted: the 35 versions stay.
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contracts")
            assert cur.fetchone()[0] == AGREEMENT_AWARDEES

    def test_an_awardee_swapped_for_another_in_its_lot_is_replaced(
        self, conn, monkeypatch
    ):
        _projected_agreement(conn)

        def substitute(cs):
            # B85432805 did not have lot 1: the correction gives it B50629187's place there.
            return [
                _rehashed(c, awardee_nif="B85432805")
                if (c.lot, c.awardee_nif) == ("1", "B50629187") else c
                for c in cs
            ]

        _reread(monkeypatch, substitute)

        r = project_boe.project_window(conn, DAY_WINDOW)

        # A change of key is a new row plus a closed one, not `modified`.
        assert (r.contracts, r.unchanged) == (35, 34)
        assert (r.withdrawn, r.replaced) == (1, 1)
        assert _agreement_closed(conn) == [("1", "B50629187")]
        assert ("1", "B85432805") in _agreement_current(conn)

    def test_a_vanishing_lot_closes_all_its_awardees(self, conn, monkeypatch):
        _projected_agreement(conn)
        _reread(monkeypatch, lambda cs: [c for c in cs if c.lot != "5"])

        r = project_boe.project_window(conn, DAY_WINDOW)

        assert (r.withdrawn, r.replaced) == (6, 0)
        assert [lot for lot, _ in _agreement_closed(conn)] == ["5"] * 6
        assert {lot for lot, _ in _agreement_current(conn)} == {"1", "2", "3", "4"}

    def test_a_lot_with_a_rejected_row_is_untouched_and_others_are_not(
        self, conn, monkeypatch
    ):
        # The second pass drops an awardee of lot 1 and one of lot 2, and the database rejects a
        # row of lot 2. Lot 1's absent one is closed; lot 2 is left alone, since a row not
        # understood is not an absent one.
        _projected_agreement(conn)

        def correct_it(cs):
            return [
                _rehashed(c, award_amount=Decimal("-1"))
                if (c.lot, c.awardee_nif) == ("2", "A47329180") else c
                for c in cs
                if (c.lot, c.awardee_nif) not in {("1", "B50629187"), ("2", "B50629187")}
            ]

        _reread(monkeypatch, correct_it)

        r = project_boe.project_window(conn, DAY_WINDOW)

        assert r.quarantined == 1
        assert (r.withdrawn, r.replaced) == (1, 0)
        assert _agreement_closed(conn) == [("1", "B50629187")]
        assert ("2", "B50629187") in _agreement_current(conn)
        # The rejected row keeps its previous version.
        assert ("2", "A47329180") in _agreement_current(conn)
        assert len(_agreement_current(conn)) == 34
        ((_, invariant, detail),) = contracts.quarantine_pending(conn, DAY_WINDOW)
        assert (invariant, detail) == (
            "inconsistent_contract", "lot 2: contracts_amount_not_negative",
        )

    def test_if_the_parser_does_not_understand_it_nothing_closes(self, conn):
        _projected_agreement(conn)
        # A version the parser does not understand is quarantined and the current rows stay.
        _save_notice(
            conn, FRAMEWORK_AGREEMENT,
            _make_fixture(FRAMEWORK_AGREEMENT).replace("Adjudicatarios", "Agraciados"),
        )

        r = project_boe.project_window(conn, DAY_WINDOW)

        assert (r.quarantined, r.contracts, r.withdrawn) == (1, 0, 0)
        assert len(_agreement_current(conn)) == AGREEMENT_AWARDEES
        assert _agreement_closed(conn) == []

    def test_running_the_correction_again_writes_nothing(self, conn, monkeypatch):
        _projected_agreement(conn)
        _reread(monkeypatch, lambda cs: [c for c in cs if c.lot != "5"])
        project_boe.project_window(conn, DAY_WINDOW)
        noted = _RecordingConnection(conn)

        r = project_boe.project_window(noted, DAY_WINDOW)

        assert (r.withdrawn, r.replaced) == (0, 0)
        assert noted.writes() == []


class TestWithdrawnOnesAreReported:
    """No database: the two report lines and the range summary."""

    def _result(self) -> project_boe.Result:
        return project_boe.Result(
            day_window=DAY_WINDOW, documents=46, formalizations=29, without_award=17,
            contracts=30, unchanged=29, quarantined=0, withdrawn=3, replaced=1,
        )

    def test_the_day_line_names_them(self, capsys):
        project_boe._inform(self._result())
        assert "3 withdrawn (1 replaced by another awardee)" in capsys.readouterr().out

    def test_a_single_window_line_names_them(self, monkeypatch, capsys):
        monkeypatch.setattr(
            project_boe, "project_window", lambda conn, day_window: self._result()
        )
        project_boe._main_one_window(None, DAY_WINDOW)
        assert "3 withdrawn (1 replaced by another awardee)" in capsys.readouterr().out

    def test_the_range_summary_adds_them_up(self, monkeypatch):
        _window_plan(
            monkeypatch,
            {
                "2025-01-01": project_boe.Result(
                    day_window="2025-01-01", documents=5, formalizations=5,
                    without_award=0, contracts=5, unchanged=5, quarantined=0,
                    withdrawn=2, replaced=1),
                "2025-01-02": project_boe.Result(
                    day_window="2025-01-02", documents=3, formalizations=3,
                    without_award=0, contracts=3, unchanged=3, quarantined=0,
                    withdrawn=4, replaced=0),
            },
        )
        summary = project_boe.project_range(
            FakeConnection(), date(2025, 1, 1), date(2025, 1, 2)
        )
        assert (summary["withdrawn"], summary["replaced"]) == (6, 1)


# ---------------------------------------------------------------------------
# a notice with written lots and in quarantine (`partials`)
# ---------------------------------------------------------------------------


@pytest.mark.db
class TestPartialNoticesAreCounted:
    """`partials` is the subset of `quarantined` that wrote at least one lot before a lot was
    rejected.
    """

    def test_a_rejected_lot_and_a_good_one_make_a_partial_notice(self, conn, monkeypatch):
        _three_notices_with_one_of_three_lots(conn)
        _reject_the_lot(monkeypatch, THREE_LOT_NOTICE, "2")

        r = project_boe.project_window(conn, DAY_WINDOW)

        assert (r.quarantined, r.partials) == (1, 1)
        assert r.contracts == 4

    def test_two_rejected_lots_and_a_good_one_are_still_one_partial_notice(
        self, conn, monkeypatch
    ):
        _three_notices_with_one_of_three_lots(conn)
        real = contracts.save_contract

        def save(conn, contract, **kwargs):
            if contract.document_id == THREE_LOT_NOTICE and contract.lot in ("1", "3"):
                contract = contract._replace(award_amount=Decimal("-1"))
            return real(conn, contract, **kwargs)

        monkeypatch.setattr(contracts, "save_contract", save)
        r = project_boe.project_window(conn, DAY_WINDOW)

        assert (r.quarantined, r.partials) == (1, 1)

    def test_with_all_lots_rejected_it_is_a_whole_quarantine(self, conn, monkeypatch):
        """With every lot rejected nothing is partial."""
        _three_notices_with_one_of_three_lots(conn)
        real = contracts.save_contract

        def save(conn, contract, **kwargs):
            if contract.document_id == THREE_LOT_NOTICE:
                contract = contract._replace(award_amount=Decimal("-1"))
            return real(conn, contract, **kwargs)

        monkeypatch.setattr(contracts, "save_contract", save)
        r = project_boe.project_window(conn, DAY_WINDOW)

        assert (r.quarantined, r.partials, r.contracts) == (1, 0, 2)

    def test_a_parser_quarantine_is_not_partial(self, conn):
        _save_notice(conn, "BOE-B-2025-8983", _make_fixture("BOE-B-2025-8983"))
        _save_notice(
            conn, THREE_LOT_NOTICE,
            _with_third_lot(_make_fixture(THREE_LOT_NOTICE)).replace(
                "Adjudicatarios", "Agraciados"
            ),
        )

        r = project_boe.project_window(conn, DAY_WINDOW)

        assert (r.quarantined, r.partials) == (1, 0)
        assert r.contracts == 1

    def test_a_repeated_key_quarantine_is_not_partial(self, conn, monkeypatch):
        real = notices.parse

        def parse(text, document_id):
            output = real(text, document_id)
            if document_id != FRAMEWORK_AGREEMENT or isinstance(
                output, notices.QuarantinedContract
            ):
                return output
            first = output[0]
            return [
                *output,
                _rehashed(first, awardee_nif=first.awardee_nif.lower()),
            ]

        monkeypatch.setattr(notices, "parse", parse)

        r = _projected_agreement(conn)

        assert (r.quarantined, r.partials, r.contracts) == (1, 0, 0)

    def test_a_second_pass_keeps_the_notice_as_partial(self, conn, monkeypatch):
        """Lots that come out unchanged count as written, or running a day again would stop on a
        whole day. Second pass: 4 unchanged, 1 quarantined, 1 partial, 0 reopened.
        """
        _three_notices_with_one_of_three_lots(conn)
        _reject_the_lot(monkeypatch, THREE_LOT_NOTICE, "2")

        first = project_boe.project_window(conn, DAY_WINDOW)
        second = project_boe.project_window(conn, DAY_WINDOW)

        assert (first.quarantined, first.partials) == (1, 1)
        assert (
            second.quarantined, second.partials, second.reopened, second.unchanged,
        ) == (1, 1, 0, 4)

    def test_a_clean_day_has_no_partials(self, conn):
        _three_notices_with_one_of_three_lots(conn)
        r = project_boe.project_window(conn, DAY_WINDOW)
        assert (r.quarantined, r.partials) == (0, 0)


class TestDayGuardDoesNotCountPartials:
    def test_all_quarantined_day_with_lots_written_does_not_stop(self):
        _day(formalizations=2, quarantined=2, partials=1)

    def test_a_single_partial_notice_day_does_not_stop_the_run(self):
        """With no denominator floor, one rejected lot would otherwise stop a whole year."""
        _day(formalizations=1, quarantined=1, partials=1)

    def test_one_partial_is_enough_for_the_day_not_to_be_whole(self):
        """`quarantined - partials` (2) is under the 3 formalizations."""
        _day(formalizations=3, quarantined=3, partials=1)


class TestRangeGuardCountsPartials:
    def test_it_raises_the_same_with_or_without_partials(self):
        for partials in (0, 3, 11):
            with pytest.raises(project_boe.RangeQuarantineShareExceeded):
                _date_range(formalizations=40, quarantined=11, partials=partials)

    def test_it_does_not_raise_at_the_threshold_even_with_partials(self):
        _date_range(formalizations=40, quarantined=10, partials=10)

    def test_the_default_value_keeps_previous_calls_valid(self):
        with pytest.raises(project_boe.RangeQuarantineShareExceeded) as excinfo:
            _date_range(formalizations=40, quarantined=11)
        assert excinfo.value.partials == 0
        assert "with lots written" not in str(excinfo.value)

    def test_the_message_names_how_many_had_lots_written(self):
        with pytest.raises(project_boe.RangeQuarantineShareExceeded) as excinfo:
            _date_range(formalizations=40, quarantined=11, partials=4)

        assert (
            "11 of the 40 formalizations that L0 held for the 2 window(s) of the range "
            "that were projected in quarantine (27.500%), 4 of them with lots written, "
            "above the range quarantine quota"
        ) in str(excinfo.value)


class TestPartialsTravelThroughTheRange:
    """No database: the window plan and `_result`."""

    def test_the_summary_adds_them_up(self, monkeypatch):
        _window_plan(
            monkeypatch,
            {
                "2025-01-01": _result("2025-01-01", 100, 1, partials=1),
                "2025-01-02": _result("2025-01-02", 100, 2, partials=2),
            },
        )
        summary = project_boe.project_range(
            FakeConnection(), date(2025, 1, 1), date(2025, 1, 2)
        )
        assert (summary["quarantined"], summary["partials"]) == (3, 3)

    def test_a_day_of_one_partial_notice_does_not_stop_project(self, monkeypatch):
        _window_plan(
            monkeypatch, {"2025-01-01": _result("2025-01-01", 1, 1, partials=1)}
        )
        summary = project_boe.project_range(
            FakeConnection(), date(2025, 1, 1), date(2025, 1, 1)
        )
        assert (summary["day_windows"], summary["partials"]) == (1, 1)

    def test_the_same_day_wholly_quarantined_does_stop_project(self, monkeypatch):
        _window_plan(
            monkeypatch, {"2025-01-01": _result("2025-01-01", 1, 1, partials=0)}
        )
        with pytest.raises(project_boe.WholeDayQuarantined):
            project_boe.project_range(FakeConnection(), date(2025, 1, 1), date(2025, 1, 1))

    def test_the_range_share_sees_the_accumulated_partials(self, monkeypatch):
        """The day guard is silent (all partial) and the range share speaks."""
        _window_plan(
            monkeypatch,
            {
                "2025-01-01": _result("2025-01-01", 20, 20, partials=20),
                "2025-01-02": _result("2025-01-02", 20, 20, partials=20),
            },
        )
        with pytest.raises(project_boe.RangeQuarantineShareExceeded) as excinfo:
            project_boe.project_range(FakeConnection(), date(2025, 1, 1), date(2025, 1, 2))

        assert excinfo.value.partials == 40
        assert "40 of them with lots written" in str(excinfo.value)
        assert excinfo.value.summary["partials"] == 40


class TestPartialsAreReported:
    def _result(self, partials: int = 2) -> project_boe.Result:
        return project_boe.Result(
            day_window=DAY_WINDOW, documents=46, formalizations=29, without_award=17,
            contracts=30, unchanged=29, quarantined=3, reopened=1,
            partials=partials,
        )

    def test_window_line_names_them_inside_the_quarantine_parentheses(
        self, capsys
    ):
        project_boe._inform(self._result())
        assert (
            "3 in quarantine (1 of them had already been marked resolved, "
            "2 with lots written)"
        ) in capsys.readouterr().out

    def test_a_single_window_line_names_them_and_it_exits_one(
        self, monkeypatch, capsys
    ):
        monkeypatch.setattr(
            project_boe, "project_window", lambda conn, day_window: self._result()
        )
        monkeypatch.setattr(
            project_boe.db_contracts, "quarantine_pending",
            lambda conn, day_window: [("BOE-B-2025-1", "inconsistent_contract", "lot 2: x")],
        )
        with pytest.raises(SystemExit) as excinfo:
            project_boe._main_one_window(None, DAY_WINDOW)

        assert excinfo.value.code == 1
        assert (
            f"{DAY_WINDOW}: 3 of 29 formalizations in quarantine (2 with lots written)"
        ) in capsys.readouterr().err

    def test_the_end_of_range_line_names_them_when_there_are_any(self, monkeypatch, capsys):
        days = _days(date(2025, 1, 1), date(2025, 1, 5))
        plan = {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 2, partials=1) for day in days}

        output = _main_with_plan(monkeypatch, plan, days[0], days[-1])

        assert (
            "10 of the 145 formalizations that L0 held for the 5 window(s) of the range "
            "that were projected in quarantine, 5 of them with lots written: under the quota"
        ) in str(output)
        assert "'partials': 5" in capsys.readouterr().out

    def test_the_end_of_range_line_is_silent_without_partials(self, monkeypatch):
        days = _days(date(2025, 1, 1), date(2025, 1, 5))
        plan = {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 2) for day in days}

        output = _main_with_plan(monkeypatch, plan, days[0], days[-1])

        assert "with lots written" not in str(output)
        assert "in quarantine: under the quota" in str(output)


# A day empty at the source is not a failure: with no notices in L0 and `no_edition` or
# `no_5a` last observed, it adds no denominator and keeps the exit code. Anything else
# is `WindowWithoutDocuments`.


def _observe(conn, day_window: str, outcome: str, hour: int = 10) -> None:
    """An observation of `day_window` with the figures its outcome demands."""
    by_outcome: dict[str, dict[str, Any]] = {
        "no_edition": {},
        "no_5a": {"summary_id": "BOE-S-2025-60", "declared": 0, "stored": 0},
        "complete": {"summary_id": "BOE-S-2025-60", "declared": 3, "stored": 3},
        "incomplete": {"summary_id": "BOE-S-2025-60", "declared": 3, "stored": 1},
        "failure": {"error": "ReadTimeout"},
    }
    figure_values = by_outcome[outcome]
    boe_observations.record_observation(
        conn, day_window=day_window, outcome=outcome,
        observed_at=datetime.fromisoformat(f"{day_window}T{hour:02d}:00:00").replace(
            tzinfo=timezone.utc),
        **figure_values,
    )


@pytest.mark.db
class TestDayEmptyFromTheSource:
    @pytest.mark.parametrize("outcome", ["no_edition", "no_5a"])
    def test_the_last_observation_says_why_it_is_empty(self, conn, outcome):
        _observe(conn, DAY_WINDOW, outcome)

        with pytest.raises(project_boe.SourceEmptiedWindow) as excinfo:
            project_boe.project_window(conn, DAY_WINDOW)

        assert excinfo.value.day_window == DAY_WINDOW
        assert excinfo.value.outcome == outcome
        # Not an ingestion failure: no `except IngestError` counts it.
        assert not isinstance(excinfo.value, IngestError)

    @pytest.mark.parametrize("outcome", [None, "failure", "incomplete", "complete"])
    def test_any_other_last_observation_is_still_a_failure(self, conn, outcome):
        if outcome is not None:
            _observe(conn, DAY_WINDOW, outcome)

        with pytest.raises(project_boe.WindowWithoutDocuments) as excinfo:
            project_boe.project_window(conn, DAY_WINDOW)

        message = str(excinfo.value)
        assert f"fetch_boe {DAY_WINDOW}" in message
        if outcome is None:
            assert "the day has no BOE observation" in message
        else:
            assert f"the last BOE observation is {outcome!r}" in message
        # `complete_flag` and `incomplete` say there were notices, so L0 contradicts them.
        assert ("contradicts" in message) == (outcome in ("complete", "incomplete"))

    def test_the_last_observation_rules_not_the_first(self, conn):
        # Observed as `failure` and then well: empty.
        _observe(conn, PREVIOUS_WINDOW, "failure", hour=8)
        _observe(conn, PREVIOUS_WINDOW, "no_edition", hour=9)
        # The other way round, the last thing known is a failure.
        _observe(conn, DAY_WINDOW, "no_edition", hour=8)
        _observe(conn, DAY_WINDOW, "failure", hour=9)

        with pytest.raises(project_boe.SourceEmptiedWindow):
            project_boe.project_window(conn, PREVIOUS_WINDOW)
        with pytest.raises(project_boe.WindowWithoutDocuments):
            project_boe.project_window(conn, DAY_WINDOW)

    def test_in_a_range_it_is_no_failure_and_adds_no_denominator(self, conn):
        _load_l0(conn, day_window=PREVIOUS_WINDOW, shift=100_000)
        _load_l0(conn, day_window=DAY_WINDOW, shift=0)
        _observe(conn, MIDDLE_WINDOW, "no_edition")

        summary = project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)

        assert summary["failures"] == 0
        assert summary["windows_with_failure"] == []
        assert summary["source_empty_days"] == {MIDDLE_WINDOW: "no_edition"}
        assert summary["day_windows"] == 2
        assert summary["formalizations"] == 2 * FORMALIZATIONS_OF_THE_DAY

    def _run_it(self, conn, monkeypatch, capsys, *arguments: str):
        monkeypatch.setattr(project_boe, "open_for_writing", lambda: conn)
        monkeypatch.setattr(project_boe.sys, "argv", ["project_boe", *arguments])
        code: int | str | None = 0
        try:
            project_boe._main()
        except SystemExit as exc:
            code = exc.code
        return code, capsys.readouterr()

    def test_a_range_with_a_sunday_exits_zero_and_names_it(self, conn, monkeypatch, capsys):
        _load_l0(conn, day_window=PREVIOUS_WINDOW, shift=100_000)
        _load_l0(conn, day_window=DAY_WINDOW, shift=0)
        _observe(conn, MIDDLE_WINDOW, "no_edition")

        code, output = self._run_it(conn, monkeypatch, capsys, PREVIOUS_WINDOW, DAY_WINDOW)

        assert code == 0
        assert "no guard stopped it" in output.out
        assert f"'source_empty_days': {{'{MIDDLE_WINDOW}': 'no_edition'}}" in output.out
        assert "'failures': 0" in output.out
        assert output.err == ""

    def test_a_range_with_an_unfetched_day_still_exits_non_zero(
        self, conn, monkeypatch, capsys
    ):
        # One day empty, one not fetched, one projected: failures are counted over all three.
        _load_l0(conn, day_window=DAY_WINDOW, shift=0)
        _observe(conn, PREVIOUS_WINDOW, "no_5a")

        code, output = self._run_it(conn, monkeypatch, capsys, PREVIOUS_WINDOW, DAY_WINDOW)

        assert code == (
            f"1 of 3 windows failed and add NO denominator to any rate:"
            f" {MIDDLE_WINDOW}"
        )
        assert f"'source_empty_days': {{'{PREVIOUS_WINDOW}': 'no_5a'}}" in output.out

    @pytest.mark.parametrize("outcome, reason", [
        ("no_edition", "the BOE published no summary that day"),
        ("no_5a", "that day's summary has no section 5A"),
    ])
    def test_a_single_source_empty_window_exits_zero_and_says_why(
        self, conn, monkeypatch, capsys, outcome, reason
    ):
        _observe(conn, DAY_WINDOW, outcome)

        code, output = self._run_it(conn, monkeypatch, capsys, DAY_WINDOW)

        assert code == 0
        assert output.out == (
            f"{DAY_WINDOW}: 0 notices in L0 and the last BOE observation is {outcome}"
            f" ({reason}): empty at the source, not a failure; nothing to project\n"
        )
        assert output.err == ""


class TestStopCarriesTheSourceEmptyOnes:
    def test_the_partial_report_names_them(self, monkeypatch):
        days = _days(date(2025, 1, 5), date(2025, 1, 7))
        plan = {
            days[0]: project_boe.SourceEmptiedWindow(days[0], "no_edition"),
            days[1]: _result(days[1], FORMALIZATIONS_OF_THE_DAY, FORMALIZATIONS_OF_THE_DAY),
            days[2]: _result(days[2], FORMALIZATIONS_OF_THE_DAY, 0),
        }
        _window_plan(monkeypatch, plan)

        with pytest.raises(project_boe.WholeDayQuarantined) as excinfo:
            project_boe.project_range(FakeConnection(), date(2025, 1, 5), date(2025, 1, 7))

        assert excinfo.value.summary is not None
        assert excinfo.value.summary["source_empty_days"] == {days[0]: "no_edition"}
        assert excinfo.value.summary["failures"] == 0
        assert excinfo.value.with_failure == ()

    def test_two_runs_do_not_share_the_empty_ones(self, monkeypatch):
        # `dict()` does not copy the inner dict of `_ZERO_SUMMARY`, so without a new one the
        # second run would inherit the first one's days.
        sunday, monday = "2025-01-05", "2025-01-06"
        _window_plan(monkeypatch, {
            sunday: project_boe.SourceEmptiedWindow(sunday, "no_edition"),
            monday: _result(monday, FORMALIZATIONS_OF_THE_DAY, 0),
        })
        first = project_boe.project_range(
            FakeConnection(), date(2025, 1, 5), date(2025, 1, 5))
        second = project_boe.project_range(
            FakeConnection(), date(2025, 1, 6), date(2025, 1, 6))

        assert first["source_empty_days"] == {sunday: "no_edition"}
        assert second["source_empty_days"] == {}


# --- the event log ----------------------


class TestEventLog:
    """`project_range` logs `projection.window`, `.empty`, `.window_failed`, `.stopped` and
    `.range`, all with `source` boe.
    """

    def test_clean_range_logs_a_window_projection_per_day_and_range_as_info(
        self, monkeypatch
    ):
        days = _days(date(2025, 1, 1), date(2025, 1, 3))
        _window_plan(
            monkeypatch, {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 2) for day in days}
        )

        with captured() as events:
            project_boe.project_range(FakeConnection(), date(2025, 1, 1), date(2025, 1, 3))

        day_windows = events.named("projection.window")
        assert [e["day_window"] for e in day_windows] == days
        assert {e["level"] for e in day_windows} == {"INFO"}
        assert {e["source"] for e in day_windows} == {"boe"}
        assert {(e["formalizations"], e["quarantined"]) for e in day_windows} == {
            (FORMALIZATIONS_OF_THE_DAY, 2)
        }
        (date_range,) = events.named("projection.range")
        assert date_range["level"] == "INFO"
        assert date_range["source"] == "boe"
        assert (date_range["since"], date_range["until"]) == ("2025-01-01", "2025-01-03")
        assert date_range["day_windows"] == 3
        assert date_range["failures"] == 0

    def test_window_without_documents_logs_error_reason_and_range_warning(
        self, monkeypatch
    ):
        days = _days(date(2025, 1, 1), date(2025, 1, 3))
        plan = {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 0) for day in days}
        plan[days[1]] = project_boe.WindowWithoutDocuments("no notices")
        _window_plan(monkeypatch, plan)

        with captured() as events:
            project_boe.project_range(FakeConnection(), date(2025, 1, 1), date(2025, 1, 3))

        assert [e["day_window"] for e in events.named("projection.window")] == [days[0], days[2]]
        (failed,) = events.named("projection.window_failed")
        assert failed["level"] == "ERROR"
        assert failed["source"] == "boe"
        assert failed["day_window"] == days[1]
        assert failed["reason"] == "WindowWithoutDocuments"
        assert "error" not in failed
        (date_range,) = events.named("projection.range")
        assert date_range["level"] == "WARNING"
        assert date_range["failures"] == 1
        assert date_range["windows_with_failure"] == [days[1]]
        assert "failure_reasons" not in date_range

    def test_a_failed_window_message_is_cut_to_400_characters(self, monkeypatch):
        day = "2025-01-02"
        _window_plan(
            monkeypatch, {day: project_boe.WindowWithoutDocuments("x" * 1000)}
        )

        with captured() as events:
            summary = project_boe.project_range(
                FakeConnection(), date(2025, 1, 2), date(2025, 1, 2)
            )

        (failed,) = events.named("projection.window_failed")
        assert "error" not in failed and "x" * 50 not in str(failed)
        (date_range,) = events.named("projection.range")
        assert "failure_reasons" not in date_range and "x" * 50 not in str(date_range)
        # The message goes on, cut, in the summary the function returns.
        message = summary["failure_reasons"][day]
        assert len(message) == project_boe.ERROR_LENGTH
        assert message.endswith("x" * 100)

    def test_source_empty_day_logs_empty_projection_as_info_and_no_failure(
        self, monkeypatch
    ):
        sunday, monday = "2025-01-05", "2025-01-06"
        _window_plan(monkeypatch, {
            sunday: project_boe.SourceEmptiedWindow(sunday, "no_edition"),
            monday: _result(monday, FORMALIZATIONS_OF_THE_DAY, 0),
        })

        with captured() as events:
            project_boe.project_range(FakeConnection(), date(2025, 1, 5), date(2025, 1, 6))

        (emptied,) = events.named("projection.empty")
        assert emptied["level"] == "INFO"
        assert emptied["source"] == "boe"
        assert emptied["day_window"] == sunday
        assert emptied["outcome"] == "no_edition"
        assert [e["day_window"] for e in events.named("projection.window")] == [monday]
        assert events.named("projection.window_failed") == []
        (date_range,) = events.named("projection.range")
        assert date_range["level"] == "INFO"
        assert date_range["source_empty_days"] == {sunday: "no_edition"}

    @pytest.mark.db
    def test_a_sunday_without_edition_leaves_an_empty_projection(self, conn):
        _load_l0(conn, day_window=PREVIOUS_WINDOW, shift=100_000)
        _load_l0(conn, day_window=DAY_WINDOW, shift=0)
        _observe(conn, MIDDLE_WINDOW, "no_edition")

        with captured() as events:
            project_boe.project_range(conn, RANGE_SINCE, RANGE_UNTIL)

        (emptied,) = events.named("projection.empty")
        assert (emptied["day_window"], emptied["outcome"]) == (MIDDLE_WINDOW, "no_edition")
        assert [e["day_window"] for e in events.named("projection.window")] == [
            PREVIOUS_WINDOW,
            DAY_WINDOW,
        ]
        assert events.named("projection.window_failed") == []

    def test_the_range_quarantine_share_leaves_projection_stopped_in_error(self, monkeypatch):
        days = _days(date(2025, 1, 1), date(2025, 1, 31))
        _window_plan(
            monkeypatch, {day: _result(day, FORMALIZATIONS_OF_THE_DAY, 12) for day in days}
        )

        with captured() as events:
            with pytest.raises(project_boe.RangeQuarantineShareExceeded) as stopped:
                project_boe.project_range(
                    FakeConnection(), date(2025, 1, 1), date(2025, 1, 31)
                )

        assert [e["day_window"] for e in events.named("projection.window")] == days[:2]
        (stop,) = events.named("projection.stopped")
        # The event carries no reasons; the exception's summary does.
        assert "failure_reasons" not in stop
        assert "failure_reasons" in stopped.value.summary
        assert stop["level"] == "ERROR"
        assert stop["source"] == "boe"
        assert stop["reason"] == "RangeQuarantineShareExceeded"
        assert stop["day_window"] == "2025-01-02"
        assert stop["day_windows"] == 2
        assert stop["quarantined"] == 24
        assert events.named("projection.range") == []
