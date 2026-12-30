"""The BOE sweep: a range of days, one ledger row per day and an exit code that describes the
range, not the loop.

Results are read from `boe_observations`, the requests counted by the fake transport and the
printed output, never from the summary the function under test returns. No socket is opened.

The calendar is January 2025, measured with 31 live requests on 2026-09-17: the 1st is the
Wednesday that published an edition without section 5A, the 4th is a Saturday (Saturdays
publish, derived from the edition counter) and the 5th is the first of the four Sundays."""

from __future__ import annotations

import json
import re
import sys
from datetime import date

import httpx
import pytest

from tests.support.connections import UnclosableConnection, open_without_lock, does_not_open
from tests.support.event_log import captured

from boe_agent.commands import sweep, sweep_boe, fetch_boe
from boe_agent.db import boe_observations as obs
from boe_agent.sources import boe
from boe_agent.network.client import STOPPED_BY_BLOCK, Client

pytestmark = pytest.mark.db

NOTICE = '<?xml version="1.0"?><documento><metadatos/></documento>'

# The measured Wednesday that publishes an edition without 5A.
THE_1ST = date(2025, 1, 1)
THE_2ND = date(2025, 1, 2)
THE_3RD = date(2025, 1, 3)
# Saturday. Saturdays publish: ten of them fit in the window up to 2025-03-12, whose summary
# declares edition 61, not 51.
THE_4TH = date(2025, 1, 4)
# Sunday, the first of the four of January 2025.
THE_5TH = date(2025, 1, 5)


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


def _ids(day: date, count_rows: int) -> list[str]:
    """Notice identifiers, distinct per day. The year is part of each one because
    `l0_documents_year_matches_window` requires it, so a notice fetched into the wrong window is
    refused by the database."""
    return [f"BOE-B-2025-{day.strftime('%m%d')}{i}" for i in range(1, count_rows + 1)]


def _summary_id(day: date) -> str:
    """`BOE-S-2025-N`, with N the day of the year minus the Sundays elapsed. That is the edition
    counter hypothesis, which fits three of the four known anchors and misses 2025-08-15 by +1.
    Here it only has to be stable and well formed: the sequence is not checked."""
    day_of_year = day.timetuple().tm_yday
    sundays = sum(
        1 for n in range(day_of_year)
        if (date(day.year, 1, 1).toordinal() + n) % 7 == 6
    )
    return f"BOE-S-{day.year}-{day_of_year - sundays}"


class FakeBoe:
    """A fake BOE serving several days at once. It picks the answer by the date that travelled in
    the URL and notes every request, so a wrong day asked and the cost of a second pass show up.

    An unconfigured day answers 404: an anomaly on a weekday, the expected absence on a Sunday."""

    def __init__(self) -> None:
        self._days: dict[str, dict] = {}
        # Every request in order: `summary:YYYY-MM-DD` or the notice identifier. Identifiers, so the
        # assertion says what was asked.
        self.requests: list[str] = []

    def publishes(self, day: date, count_rows: int, *, failing: tuple[str, ...] = ()) -> None:
        self._days[day.isoformat()] = {
            "kind": "5a", "ids": _ids(day, count_rows), "failing": set(failing)
        }

    def without_5a(self, day: date) -> None:
        self._days[day.isoformat()] = {"kind": "no_5a"}

    def without_edition(self, day: date) -> None:
        self._days[day.isoformat()] = {"kind": "404"}

    def unreadable(self, day: date) -> None:
        """A 5A that exists and yields no identifier: an unknown shape, not a quiet day."""
        self._days[day.isoformat()] = {"kind": "unreadable"}

    def network_cut(self, day: date) -> None:
        self._days[day.isoformat()] = {"kind": "transport_double"}

    def blocked(self, day: date) -> None:
        """The WAF answers `day`'s summary with its block page: HTML with status 200."""
        self._days[day.isoformat()] = {"kind": "blocked"}

    def not_json(self, day: date) -> None:
        """`day`'s summary arrives with 200 and a body that is neither JSON nor HTML."""
        self._days[day.isoformat()] = {"kind": "not_json"}

    def ids_of(self, day: date) -> list[str]:
        return list(self._days[day.isoformat()]["ids"])

    @property
    def requested_summaries(self) -> list[str]:
        return [p.split(":", 1)[1] for p in self.requests if p.startswith("summary:")]

    @property
    def requested_notices(self) -> list[str]:
        return [p for p in self.requests if not p.startswith("summary:")]

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/sumario/" in url:
            compact = url.rsplit("/", 1)[-1]
            day_window = f"{compact[:4]}-{compact[4:6]}-{compact[6:8]}"
            self.requests.append(f"summary:{day_window}")
            day = self._days.get(day_window, {"kind": "404"})
            if day["kind"] == "404":
                return httpx.Response(404, content=b"<response/>")
            if day["kind"] == "transport_double":
                # A network cut: not an `IngestError`, and `Client` re-raises it once retries run out.
                raise httpx.ConnectError("")
            if day["kind"] == "blocked":
                return httpx.Response(200, content=b"<html>Rejected page</html>")
            if day["kind"] == "not_json":
                return httpx.Response(200, content=b"<<<")
            if day["kind"] == "no_5a":
                return httpx.Response(200, content=_summary_without_5a(day_window).encode())
            if day["kind"] == "unreadable":
                return httpx.Response(200, content=_summary_with_empty_5a(day_window).encode())
            return httpx.Response(
                200, content=_summary_json(day_window, day["ids"]).encode()
            )
        identifier = url.rsplit("id=", 1)[-1]
        self.requests.append(identifier)
        for day in self._days.values():
            if identifier in day.get("failing", ()):
                return httpx.Response(404, content=b"<response/>")
        return httpx.Response(200, content=NOTICE.encode())


def _summary_json(day_window: str, ids) -> str:
    day = date.fromisoformat(day_window)
    return json.dumps({"data": {"sumario": {"metadatos": {}, "diario": [{
        "sumario_diario": {"identificador": _summary_id(day)},
        "seccion": [{"codigo": "5A", "departamento": [
            {"item": [{"identificador": i, "titulo": "t"} for i in ids]}]}],
    }]}}})


def _summary_without_5a(day_window: str) -> str:
    """2025-01-01 as measured: sections `1`, `2A`, `2B` and `3`."""
    day = date.fromisoformat(day_window)
    return json.dumps({"data": {"sumario": {"metadatos": {}, "diario": [{
        "sumario_diario": {"identificador": _summary_id(day)},
        "seccion": [
            {"codigo": c, "departamento": [{"item": {"identificador": f"BOE-A-2025-{n}"}}]}
            for n, c in enumerate(("1", "2A", "2B", "3"), start=1)
        ],
    }]}}})


def _summary_with_empty_5a(day_window: str) -> str:
    day = date.fromisoformat(day_window)
    return json.dumps({"data": {"sumario": {"metadatos": {}, "diario": [{
        "sumario_diario": {"identificador": _summary_id(day)},
        "seccion": [{"codigo": "5A", "departamento": []}],
    }]}}})


def _client(handler) -> Client:
    """A client with a fake transport, which is what allows it not to pause."""
    return Client(transport=httpx.MockTransport(handler), retries=1)


def _rows(conn) -> list[tuple]:
    """Every observation of the ledger, in the order written."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT day_window, outcome, summary_id, declared, stored,"
            " error FROM boe_observations ORDER BY id"
        )
        return cur.fetchall()


def _outcomes(conn) -> dict[str, str]:
    return {f[0]: f[1] for f in _rows(conn)}


def _sweep(conn, source: FakeBoe, since: date, until: date, **kw) -> dict:
    with _client(source.handler) as client:
        return sweep_boe.sweep_range(conn, client, since=since, until=until, **kw)


def _month(source: FakeBoe) -> FakeBoe:
    """The first five days of January 2025: the 1st without 5A, the 2nd to the 4th with notices,
    the 5th a Sunday without edition."""
    source.without_5a(THE_1ST)
    source.publishes(THE_2ND, 2)
    source.publishes(THE_3RD, 1)
    source.publishes(THE_4TH, 1)
    source.without_edition(THE_5TH)
    return source


# --------------------------------------------------------- the range


class TestDateArithmeticDecidesTheRange:
    """`range_days` is reused, not reinvented."""

    def test_it_is_literally_the_bdns_sweep_function(self):
        """Identity rather than behaviour: a copy passes any behaviour test the day it is written and
        diverges later."""
        assert sweep_boe.range_days is sweep.range_days

    def test_an_inverted_range_is_refused_without_requesting_anything(self, conn):
        """A sweep of zero days would report "0 days, 0 failures" about a range nobody looked at."""
        source = FakeBoe()
        with pytest.raises(ValueError, match="the range is reversed"):
            _sweep(conn, source, THE_3RD, THE_2ND)
        assert source.requests == []
        assert _rows(conn) == []

    def test_the_range_crosses_the_end_of_a_31_day_month(self, conn):
        source = FakeBoe()
        for day in (date(2025, 1, 30), date(2025, 1, 31), date(2025, 2, 1)):
            source.publishes(day, 1)
        _sweep(conn, source, date(2025, 1, 30), date(2025, 2, 1))
        assert source.requested_summaries == ["2025-01-30", "2025-01-31", "2025-02-01"]


# -------------------------------------------------- failures of one day


class TestFailingDayDoesNotAbortTheSweep:
    """What the sweep may swallow is a narrow, named set."""

    def test_a_network_cut_leaves_a_failure_and_the_month_goes_on(self, conn):
        """`httpx.TransportError` is not `IngestError`: the `Client` re-raises it, so the sweep must
        name it."""
        source = _month(FakeBoe())
        source.network_cut(THE_3RD)

        summary = _sweep(conn, source, THE_1ST, THE_5TH)

        outcomes = _outcomes(conn)
        assert outcomes["2025-01-03"] == obs.OUTCOME_FAILED
        # The days after the failure were swept too.
        assert outcomes["2025-01-04"] == obs.OUTCOME_COMPLETE
        assert outcomes["2025-01-05"] == obs.OUTCOME_NO_EDITION
        assert summary["days"] == 5 and summary["failures"] == 1

    def test_the_diagnosis_carries_the_type_as_well_as_the_message(self, conn):
        """`ConnectError('')` exists, and `boe_observations_error_not_empty` would refuse an empty text."""
        source = _month(FakeBoe())
        source.network_cut(THE_3RD)
        _sweep(conn, source, THE_1ST, THE_5TH)

        error = {f[0]: f[5] for f in _rows(conn)}["2025-01-03"]
        assert error.startswith("ConnectError")

    def test_a_keyerror_propagates_raw_and_stops_the_sweep(self, conn, monkeypatch):
        """A bug swallowed by the orchestrator would be a day skipped behind a clean report."""
        source = _month(FakeBoe())
        real = fetch_boe.fetch_day

        def fail(conn_, client, day, **kw):
            if day == THE_2ND:
                raise KeyError("a key nobody foresaw")
            return real(conn_, client, day, **kw)

        monkeypatch.setattr(fetch_boe, "fetch_day", fail)
        with pytest.raises(KeyError):
            _sweep(conn, source, THE_1ST, THE_5TH)

        # What was noted before the bug stays noted: each day commits its own.
        assert list(_outcomes(conn)) == ["2025-01-01"]

    def test_an_unreadable_summary_aborts_the_range_and_is_not_noted(self, conn):
        """An unreadable summary is a schema change, not a bad day: none of the 31 live summaries of
        January 2025 produced one."""
        source = _month(FakeBoe())
        source.unreadable(THE_3RD)

        with pytest.raises(boe.UnreadableSummary):
            _sweep(conn, source, THE_1ST, THE_5TH)

        # Neither a row for the day that found it nor later days swept.
        assert list(_outcomes(conn)) == ["2025-01-01", "2025-01-02"]
        assert source.requested_summaries == ["2025-01-01", "2025-01-02", "2025-01-03"]

class TestStoppedClientStopsTheSweep:
    """After noting the day on which the client stopped, the sweep leaves the loop, and
    `exit_reasons` says how far it got."""

    def test_a_block_on_day_2_of_3_leaves_two_rows_and_does_not_request_day_3(self, conn):
        source = FakeBoe()
        source.publishes(THE_2ND, 1)
        source.blocked(THE_3RD)
        source.publishes(THE_4TH, 1)

        with _client(source.handler) as client:
            summary = sweep_boe.sweep_range(conn, client, since=THE_2ND, until=THE_4TH)
            assert client.stop is not None
            assert client.stop.reason == STOPPED_BY_BLOCK

        assert [f[0] for f in _rows(conn)] == ["2025-01-02", "2025-01-03"]
        assert _outcomes(conn)["2025-01-03"] == obs.OUTCOME_FAILED
        assert source.requested_summaries == ["2025-01-02", "2025-01-03"]
        assert (
            "the sweep covered 2 days of the 3 in the requested range"
            in sweep_boe.exit_reasons(summary)
        )


# ------------------------------------------------------- one row per day


class TestOneRowPerDayPerPass:
    def test_each_day_of_the_range_leaves_exactly_one_row(self, conn):
        _sweep(conn, _month(FakeBoe()), THE_1ST, THE_5TH)
        day_windows = [f[0] for f in _rows(conn)]
        assert day_windows == [
            "2025-01-01", "2025-01-02", "2025-01-03", "2025-01-04", "2025-01-05"
        ]

    def test_an_identical_second_pass_writes_not_one_row(self, conn):
        """Without an idempotent `record_observation`, a month swept five times would have 155 rows for
        31 facts."""
        source = _month(FakeBoe())
        _sweep(conn, source, THE_1ST, THE_5TH)
        before = _rows(conn)

        states = []
        _sweep(
            conn, _month(FakeBoe()), THE_1ST, THE_5TH,
            on_complete=lambda r: states.append(r.state),
        )

        assert _rows(conn) == before
        assert states == ["unchanged"] * 5

    def test_a_day_that_changes_outcome_does_add_a_row(self, conn):
        """The counterweight: a ledger that never wrote would pass the test above. The old row stays."""
        broken = FakeBoe()
        broken.publishes(THE_2ND, 2, failing=(_ids(THE_2ND, 2)[1],))
        _sweep(conn, broken, THE_2ND, THE_2ND)
        assert [f[1] for f in _rows(conn)] == [obs.OUTCOME_INCOMPLETE]

        whole = FakeBoe()
        whole.publishes(THE_2ND, 2)
        _sweep(conn, whole, THE_2ND, THE_2ND)
        assert [f[1] for f in _rows(conn)] == [
            obs.OUTCOME_INCOMPLETE, obs.OUTCOME_COMPLETE
        ]


# ----------------------------------------------------- outcome mapping


class TestOutcomeMappingIsTotalAndExplicit:
    def test_every_ledger_outcome_has_its_counter(self):
        """A new outcome has to break here, not stop being counted in silence."""
        assert set(sweep_boe._COUNTER) == set(obs.OUTCOMES)

    def test_the_database_accepts_the_four_outcomes_of_a_fetched_day(self, conn):
        """The rows are written to a real Postgres, so `boe_observations_outcome_coherent` decides
        whether the mapping is coherent."""
        source = _month(FakeBoe())
        # A fifth, incomplete day, so the four branches of the mapping have input in one pass.
        source.publishes(THE_3RD, 2, failing=(_ids(THE_3RD, 2)[1],))
        _sweep(conn, source, THE_1ST, THE_5TH)

        rows = {f[0]: f for f in _rows(conn)}
        assert rows["2025-01-01"][1:] == (
            obs.OUTCOME_NO_5A, _summary_id(THE_1ST), 0, 0, None
        )
        assert rows["2025-01-02"][1:] == (
            obs.OUTCOME_COMPLETE, _summary_id(THE_2ND), 2, 2, None
        )
        assert rows["2025-01-03"][1:] == (
            obs.OUTCOME_INCOMPLETE, _summary_id(THE_3RD), 2, 1, None
        )
        assert rows["2025-01-05"][1:] == (
            obs.OUTCOME_NO_EDITION, None, None, None, None
        )

    def test_a_day_declaring_zero_without_being_no_5a_is_a_contradiction(self):
        """A declared zero is already `without_5a`; `complete` requires `declared > 0`, as the database
        does."""
        impossible = fetch_boe.Result(
            0, 0, [], without_edition=False, without_5a=False, summary_id="BOE-S-2025-1"
        )
        with pytest.raises(ValueError, match="contradiction"):
            sweep_boe._day_result("2025-01-02", impossible)

    def test_a_day_with_both_no_edition_and_no_5a_raises(self):
        """Both flags true at once are two different facts merged into one."""
        impossible = fetch_boe.Result(
            0, 0, [], without_edition=True, without_5a=True
        )
        with pytest.raises(ValueError, match="never true together"):
            sweep_boe._day_result("2025-01-05", impossible)

    def test_complete_requires_that_none_is_missing(self):
        with_missing = fetch_boe.Result(
            2, 1, ["BOE-B-2025-2"], without_edition=False, without_5a=False,
            summary_id="BOE-S-2025-1",
        )
        assert sweep_boe._day_result(
            "2025-01-02", with_missing
        ).outcome == obs.OUTCOME_INCOMPLETE

    def test_stored_counts_the_declared_ones_present_not_everything_there_is(
        self, conn
    ):
        """A day whose summary shrank. L0 deletes nothing, so it can hold 3 notices of a day that now
        declares 2. The ledger's `stored` counts how many of the declared ones are present; the total
        on disk would break both the `complete` and `incomplete` branches of the CHECK."""
        shrunk = fetch_boe.Result(
            2, 3, [], without_edition=False, without_5a=False,
            summary_id=_summary_id(THE_2ND),
        )
        observation = sweep_boe._day_result("2025-01-02", shrunk)
        assert (observation.outcome, observation.declared,
                observation.stored) == (obs.OUTCOME_COMPLETE, 2, 2)
        # And the database accepts it.
        assert obs.record_observation(
            conn, day_window="2025-01-02", outcome=observation.outcome,
            summary_id=observation.summary_id, declared=observation.declared,
            stored=observation.stored,
        ) == "new"


# -------------------------------------------------------- completeness


class TestRangeCompleteness:
    def test_a_month_nobody_has_swept_is_not_complete(self, conn):
        c = sweep_boe.range_completeness(
            conn, since=date(2025, 1, 1), until=date(2025, 1, 31)
        )
        assert (c["requested_days"], c["never_attempted"]) == (31, 31)
        assert c["complete"] is False

    def test_the_seven_branches_have_a_population_and_add_up_to_the_denominator(self, conn):
        """If the branches stopped adding up to the calendar, the published figure would have a silent
        hole the size of the difference."""
        source = _month(FakeBoe())
        source.publishes(THE_3RD, 2, failing=(_ids(THE_3RD, 2)[1],))   # incomplete
        source.network_cut(THE_4TH)                             # failure
        _sweep(conn, source, THE_1ST, THE_4TH)   # day 5 is not swept: never attempted

        # A day the ledger calls complete without backing in L0: no normal pass produces it.
        obs.record_observation(
            conn, day_window="2025-01-06", outcome=obs.OUTCOME_COMPLETE,
            summary_id=_summary_id(date(2025, 1, 6)), declared=4, stored=4,
        )

        c = sweep_boe.range_completeness(
            conn, since=THE_1ST, until=date(2025, 1, 6)
        )
        assert (c["complete_days"], c["no_5a"], c["no_edition"], c["incomplete"],
                c["failed"], c["never_attempted"], c["unbacked"]) == (
            1, 1, 0, 1, 1, 1, 1
        )
        assert c["requested_days"] == 6
        assert c["complete"] is False

    def test_a_range_whose_only_defect_is_an_incomplete_day_is_not_complete(
        self, conn
    ):
        """The test above has failed, unattempted and unbacked days too, so dropping `incomplete` from
        the formula of `complete` left it green. Only a range with this single defect catches it."""
        source = FakeBoe()
        source.publishes(THE_2ND, 2, failing=(_ids(THE_2ND, 2)[1],))
        _sweep(conn, source, THE_2ND, THE_2ND)

        c = sweep_boe.range_completeness(conn, since=THE_2ND, until=THE_2ND)
        assert (c["incomplete"], c["failed"], c["never_attempted"],
                c["unbacked"]) == (1, 0, 0, 0)
        assert c["complete"] is False

    def test_a_truly_fetched_day_does_count_as_complete(self, conn):
        """Positive control of the backing branch: an `_l0_backs` always `False` would pass above."""
        source = FakeBoe()
        source.publishes(THE_2ND, 2)
        _sweep(conn, source, THE_2ND, THE_2ND)

        c = sweep_boe.range_completeness(conn, since=THE_2ND, until=THE_2ND)
        assert (c["complete_days"], c["unbacked"]) == (1, 0)
        assert c["complete"] is True

    def test_a_day_without_5a_needs_its_summary_in_l0(self, conn):
        """A day published without contracting leaves one proof, its summary."""
        obs.record_observation(
            conn, day_window="2025-01-01", outcome=obs.OUTCOME_NO_5A,
            summary_id=_summary_id(THE_1ST), declared=0, stored=0,
        )
        c = sweep_boe.range_completeness(conn, since=THE_1ST, until=THE_1ST)
        assert (c["no_5a"], c["unbacked"]) == (0, 1)

    def test_sunday_is_not_asked_for_backing_in_l0(self, conn):
        """A 404 leaves no bytes, so asking L0 to back a Sunday would make `complete` unreachable for
        any range longer than six days."""
        _sweep(conn, _month(FakeBoe()), THE_5TH, THE_5TH)
        c = sweep_boe.range_completeness(conn, since=THE_5TH, until=THE_5TH)
        assert (c["no_edition"], c["unbacked"]) == (1, 0)
        assert c["complete"] is True

    def test_never_attempted_days_come_out_as_contiguous_ranges(self, conn):
        """The stretches are the whole list, compressed into what the operator can hand back to the
        command."""
        source = FakeBoe()
        source.publishes(THE_3RD, 1)
        _sweep(conn, source, THE_3RD, THE_3RD)

        c = sweep_boe.range_completeness(conn, since=THE_1ST, until=THE_5TH)
        assert c["never_attempted_ranges"] == [
            ("2025-01-01", "2025-01-02"), ("2025-01-04", "2025-01-05")
        ]

    def test_it_does_not_look_at_days_outside_the_range(self, conn):
        _sweep(conn, _month(FakeBoe()), THE_1ST, THE_5TH)
        c = sweep_boe.range_completeness(conn, since=THE_2ND, until=THE_3RD)
        assert c["requested_days"] == 2 and c["never_attempted"] == 0

    def test_an_inverted_range_is_refused(self, conn):
        with pytest.raises(ValueError, match="the range is reversed"):
            sweep_boe.range_completeness(conn, since=THE_3RD, until=THE_2ND)

    def test_if_the_two_ledger_queries_disagree_it_stops(
        self, conn, monkeypatch
    ):
        """`days_never_attempted` is written over `range_coverage`, so today they cannot disagree and
        the guard has no real input. One of the two is made to lie here."""
        monkeypatch.setattr(
            obs, "days_never_attempted", lambda conn, *, day_windows: []
        )
        with pytest.raises(ValueError, match="two answers"):
            sweep_boe.range_completeness(conn, since=THE_1ST, until=THE_5TH)

    def test_the_population_travels_with_the_figure(self, conn):
        """Whoever consumes the result gets the name of what was counted along with the number."""
        c = sweep_boe.range_completeness(conn, since=THE_1ST, until=THE_5TH)
        assert c["population"] == "complete against the summary the source served"


class TestSummaryDescribesTheRange:
    def test_the_summary_carries_the_range_and_its_denominator(self, conn):
        summary = _sweep(conn, _month(FakeBoe()), THE_1ST, THE_5TH)
        assert (summary["since"], summary["until"]) == ("2025-01-01", "2025-01-05")
        assert summary["requested_days"] == 5

    def test_completeness_is_reread_from_the_ledger_not_from_the_counters(self, conn):
        """The counters come from the loop; completeness comes from a later query over the calendar."""
        source = _month(FakeBoe())
        _sweep(conn, source, THE_2ND, THE_3RD)   # only two of the five days

        summary = _sweep(conn, source, THE_2ND, THE_3RD)
        c = summary["completeness"]
        assert (c["requested_days"], c["complete_days"]) == (2, 2)
        # Asking for the whole range, the other three days are recorded as never attempted.
        whole = sweep_boe.range_completeness(conn, since=THE_1ST, until=THE_5TH)
        assert whole["never_attempted"] == 3

    def test_skipped_notices_are_counted(self, conn):
        """Without the figure, a re-run that requests and writes nothing looks like a day nothing was
        known about."""
        source = _month(FakeBoe())
        _sweep(conn, source, THE_1ST, THE_5TH)
        second = _sweep(conn, _month(FakeBoe()), THE_1ST, THE_5TH)
        assert second["skipped"] == 4   # 2 + 1 + 1 notices already on disk


class TestEventLog:
    """The sweep logs one `sweep.day` per day and one `sweep.range` at the end, with `source` boe.
    The line read is the one the real handler wrote."""

    def test_a_clean_month_leaves_one_sweep_day_event_per_day_at_info(self, conn):
        with captured() as events:
            _sweep(conn, _month(FakeBoe()), THE_1ST, THE_5TH)

        days = events.named("sweep.day")
        assert [(e["day_window"], e["outcome"]) for e in days] == [
            ("2025-01-01", obs.OUTCOME_NO_5A),
            ("2025-01-02", obs.OUTCOME_COMPLETE),
            ("2025-01-03", obs.OUTCOME_COMPLETE),
            ("2025-01-04", obs.OUTCOME_COMPLETE),
            ("2025-01-05", obs.OUTCOME_NO_EDITION),
        ]
        assert {e["level"] for e in days} == {"INFO"}
        assert {e["source"] for e in days} == {"boe"}
        assert all(e["seconds"] >= 0 for e in days)

        (date_range,) = events.named("sweep.range")
        assert date_range["level"] == "INFO"
        assert date_range["source"] == "boe"
        assert date_range["requested_days"] == 5
        assert date_range["completeness"]["complete"] is True

    def test_a_failed_day_rises_to_warning_and_so_does_the_range(self, conn):
        source = _month(FakeBoe())
        source.network_cut(THE_3RD)
        with captured() as events:
            _sweep(conn, source, THE_1ST, THE_5TH)

        by_day = {e["day_window"]: e for e in events.named("sweep.day")}
        assert len(by_day) == 5
        bad = by_day["2025-01-03"]
        assert bad["level"] == "WARNING"
        assert bad["outcome"] == obs.OUTCOME_FAILED
        assert bad["error"].startswith("ConnectError")
        assert [e["level"] for v, e in by_day.items() if v != "2025-01-03"] == ["INFO"] * 4

        (date_range,) = events.named("sweep.range")
        assert date_range["level"] == "WARNING"
        assert date_range["failures"] == 1
        assert date_range["completeness"]["complete"] is False

    def test_an_incomplete_day_is_also_a_warning(self, conn):
        source = _month(FakeBoe())
        source.publishes(THE_3RD, 2, failing=(_ids(THE_3RD, 2)[1],))
        with captured() as events:
            _sweep(conn, source, THE_1ST, THE_5TH)

        by_day = {e["day_window"]: e for e in events.named("sweep.day")}
        assert by_day["2025-01-03"]["outcome"] == obs.OUTCOME_INCOMPLETE
        assert by_day["2025-01-03"]["level"] == "WARNING"
        assert by_day["2025-01-02"]["level"] == "INFO"
        (date_range,) = events.named("sweep.range")
        assert date_range["level"] == "WARNING"


class TestExitReasons:
    """The exit code is a function of the range. Tested apart from `_main` so that every branch has
    input. The day to be named is inside the range, so a reason that only printed the ends cannot
    name it, and each reason is also told apart by its sentence."""

    # Strictly inside [2025-01-01, 2025-01-05].
    INTERIOR_DAY = "2025-01-03"

    @staticmethod
    def _summary(**changes) -> dict:
        completeness: dict[str, object] = {
            "since": "2025-01-01",
            "until": "2025-01-05",
            "requested_days": 5,
            "population": sweep_boe.COVERAGE,
            "complete_days": 3,
            "no_5a": 1,
            "no_edition": 1,
            "incomplete": 0,
            "failed": 0,
            "never_attempted": 0,
            "unbacked": 0,
            "incomplete_windows": [],
            "failed_windows": [],
            "unbacked_windows": [],
            "never_attempted_ranges": [],
            "complete": True,
        }
        base: dict[str, object] = {
            "days": 5,
            "requested_days": 5,
            "failures": 0,
            "windows_with_failure": [],
            "completeness": completeness,
        }
        completeness.update(changes.pop("completeness", {}))
        base.update(changes)
        return base

    def test_a_clean_sweep_gives_no_reason(self):
        """Positive control: an `exit_reasons` that always returned something would pass the rest."""
        assert sweep_boe.exit_reasons(self._summary()) == []

    def test_a_failed_day_gives_two_reasons_and_they_say_different_things(self):
        """`failures` says what broke in this run; `failed` what the ledger records as broken, including
        earlier passes."""
        reasons = sweep_boe.exit_reasons(self._summary(
            failures=1,
            windows_with_failure=[self.INTERIOR_DAY],
            completeness={
                "complete_days": 2, "failed": 1,
                "failed_windows": [self.INTERIOR_DAY], "complete": False,
            },
        ))
        from_the_invocation = [m for m in reasons if "swept days failed" in m]
        in_ledger = [m for m in reasons if "recorded as failed in the ledger" in m]
        assert len(reasons) == 2, reasons
        assert len(from_the_invocation) == 1 and len(in_ledger) == 1, reasons
        assert self.INTERIOR_DAY in from_the_invocation[0]
        assert "1 of the 5 days" in in_ledger[0]

    def test_a_failure_inherited_from_another_pass_gives_a_single_reason(self):
        reasons = sweep_boe.exit_reasons(self._summary(
            completeness={
                "complete_days": 2, "failed": 1,
                "failed_windows": [self.INTERIOR_DAY], "complete": False,
            },
        ))
        assert len(reasons) == 1, reasons
        assert "recorded as failed in the ledger" in reasons[0]

    def test_a_half_done_range_without_any_failure_gives_a_reason(self):
        """A sweep that collected 20 of 31 days cannot exit 0, and `failures` does not count the other
        11 because the loop never reached them."""
        reasons = sweep_boe.exit_reasons(self._summary(
            days=2, requested_days=2,
            completeness={
                "requested_days": 31, "until": "2025-01-31",
                "complete_days": 20, "no_5a": 0, "no_edition": 0,
                "never_attempted": 11,
                "never_attempted_ranges": [("2025-01-21", "2025-01-31")],
                "complete": False,
            },
        ))
        assert len(reasons) == 1, reasons
        # The figure with its denominator, and the whole stretch to hand back to the command.
        assert "11 of the 31 days" in reasons[0]
        assert "were never attempted" in reasons[0]
        assert "2025-01-21..2025-01-31" in reasons[0]

    def test_an_incomplete_day_in_the_ledger_gives_a_reason(self):
        reasons = sweep_boe.exit_reasons(self._summary(
            completeness={
                "complete_days": 2, "incomplete": 1,
                "incomplete_windows": [self.INTERIOR_DAY], "complete": False,
            },
        ))
        assert len(reasons) == 1, reasons
        assert "recorded as incomplete in the ledger" in reasons[0]
        assert self.INTERIOR_DAY in reasons[0] and "1 of the 5 days" in reasons[0]

    def test_a_day_without_backing_in_l0_gives_a_reason(self):
        reasons = sweep_boe.exit_reasons(self._summary(
            completeness={
                "complete_days": 2, "unbacked": 1,
                "unbacked_windows": [self.INTERIOR_DAY],
                "complete": False,
            },
        ))
        assert len(reasons) == 1, reasons
        # Written out: with `sweep_boe.NO_BACKING_REASON` here, weakening the constant stayed green.
        assert ("recorded as collected in the ledger and l0_documents does not back them"
                in reasons[0])
        assert self.INTERIOR_DAY in reasons[0]
        assert "1 of the 5 days" in reasons[0]

    def test_walking_fewer_days_than_requested_gives_a_reason(self):
        """No caller can produce this today; if one ever does, it must not pass with a smaller
        denominator."""
        reasons = sweep_boe.exit_reasons(self._summary(days=3))
        assert any("covered 3 days of the 5" in m for m in reasons)

    def test_the_closing_guard_names_the_whole_population(self):
        """`complete` false with no reason would be exit code zero on a range just declared incomplete."""
        reasons = sweep_boe.exit_reasons(self._summary(
            completeness={"complete": False},
        ))
        assert len(reasons) == 1, reasons
        assert "complete against the summary the source served" in reasons[0]


# ----------------------------------------------------------- resumption


class TestSweepIsResumable:
    """Relaunching a month cut half way costs one summary per done day, plus what is missing of the
    half done one. Requests are counted because re-downloading writes no SQL."""

    def test_done_days_cost_one_summary_and_the_half_done_day_requests_its_rest(
        self, conn
    ):
        missing = _ids(THE_3RD, 2)[1]
        first = FakeBoe()
        first.without_5a(THE_1ST)
        first.publishes(THE_2ND, 2)
        first.publishes(THE_3RD, 2, failing=(missing,))
        _sweep(conn, first, THE_1ST, THE_3RD)   # the month dies here
        assert _outcomes(conn)["2025-01-03"] == obs.OUTCOME_INCOMPLETE

        second = _month(FakeBoe())
        second.publishes(THE_3RD, 2)
        _sweep(conn, second, THE_1ST, THE_5TH)

        # Summaries are always requested, since the declared set comes from them: one per calendar
        # day, Sunday included.
        assert second.requested_summaries == [
            "2025-01-01", "2025-01-02", "2025-01-03", "2025-01-04", "2025-01-05"
        ]
        # Of notices, only the missing one and those of the new day.
        assert second.requested_notices == [missing, *_ids(THE_4TH, 1)]
        assert _outcomes(conn)["2025-01-03"] == obs.OUTCOME_COMPLETE


# -------------------------------------------------------------- the CLI


class TransportThatMustNotBeUsed(httpx.BaseTransport):
    """A transport that raises if used, for the mode that requests nothing."""

    def handle_request(self, request):  # pragma: no cover - must not be called
        raise AssertionError(f"--completeness requested {request.url}")


@pytest.fixture
def run_command(db_connection, monkeypatch, capsys):
    """Runs `_main` against an empty database, so that a `_main` that did not migrate would be seen,
    and a fake BOE. `--completeness` opens with `connect_db` and the sweeping mode with `open_for_writing`;
    the other way of opening raises."""

    def _run_it(source, *argv: str):
        transport_double = (
            TransportThatMustNotBeUsed() if source is None
            else httpx.MockTransport(source.handler)
        )
        if argv[:1] == ("--completeness",):
            monkeypatch.setattr(
                sweep_boe, "open_for_writing", does_not_open("--completeness opens with connect_db")
            )
            monkeypatch.setattr(
                sweep_boe, "connect_db", lambda: UnclosableConnection(db_connection)
            )
        else:
            monkeypatch.setattr(sweep_boe, "open_for_writing", open_without_lock(db_connection))
            monkeypatch.setattr(
                sweep_boe, "connect_db",
                does_not_open("the sweeping mode opens with open_for_writing, not connect_db"),
            )
        monkeypatch.setattr(
            sweep_boe, "Client",
            lambda: Client(transport=transport_double, retries=1),
        )
        monkeypatch.setattr(sys, "argv", ["sweep_boe", *argv])
        code: int | str | None = 0
        try:
            sweep_boe._main()
        except SystemExit as output:
            code = output.code
        return code, capsys.readouterr()

    return _run_it


class TestCLI:
    def test_a_whole_clean_month_exits_0(self, run_command):
        code, output = run_command(_month(FakeBoe()), "2025-01-01", "2025-01-05")
        assert code == 0, output.out
        # Each day has its own sentence.
        assert "no edition (404 observed, not assumed)" in output.out
        assert "without section 5A" in output.out

    def test_an_incomplete_day_leaves_the_range_failing(self, run_command):
        source = _month(FakeBoe())
        source.publishes(THE_3RD, 2, failing=(_ids(THE_3RD, 2)[1],))
        code, output = run_command(source, "2025-01-01", "2025-01-05")
        assert code != 0
        assert "recorded as incomplete in the ledger" in str(code)

    def test_the_unswept_days_of_the_month_appear_in_the_report(self, run_command):
        """Two days of five are swept and the five are asked about."""
        run_command(_month(FakeBoe()), "2025-01-02", "2025-01-03")
        code, output = run_command(None, "--completeness", "2025-01-01", "2025-01-05")

        assert code != 0
        assert "never attempted: 2025-01-04 .. 2025-01-05" in output.out
        assert "3 of the 5 days" in str(code)

    def test_the_report_names_the_whole_population_and_never_just_complete(
        self, run_command
    ):
        """There is no second witness for the summary: if BOE declared fewer notices, the store would
        match it and report 100%. So the figure is never called just "complete". The phrase is
        written out here, so that changing `COVERAGE` to mean something else fails."""
        _, output = run_command(_month(FakeBoe()), "2025-01-01", "2025-01-05")
        assert "complete against the summary the source served: True" in output.out
        assert "days that are complete against the summary the source served" in output.out
        # No line of the range's report says just "complete". The report starts at the completeness
        # header: before it are the per day lines, where `complete` is the outcome of one day.
        fragment = output.out.split("completeness of [", 1)[1]
        for line in fragment.splitlines():
            # `\b` so that `incomplete`, another state, does not count.
            if re.search(r"\bcomplete\b", line):
                assert "against the summary the source served" in line, line

    def test_completeness_mode_requests_nothing_from_boe(self, conn, run_command):
        """The assertion on the output is the positive control: the usage `SystemExit` would pass
        without it."""
        code, output = run_command(None, "--completeness", "2025-01-01", "2025-01-31")
        assert code != 0
        assert "31 days" in output.out
        assert "31 of 31  NEVER ATTEMPTED" in output.out

    def test_the_re_observe_flag_comes_through_from_the_command_line(self, run_command):
        """"BOE does not rewrite" is a premise about the source, so there is a way to force it."""
        run_command(_month(FakeBoe()), "2025-01-01", "2025-01-05")
        forced = _month(FakeBoe())
        code, _ = run_command(forced, "--re-observe", "2025-01-01", "2025-01-05")
        assert code == 0
        assert forced.requested_notices == [
            *_ids(THE_2ND, 2), *_ids(THE_3RD, 1), *_ids(THE_4TH, 1)
        ]

    def test_a_misspelled_flag_shows_the_usage(self, run_command):
        """A mistyped flag cannot fall silently into the path that spends less."""
        code, _ = run_command(None, "--re-observ", "2025-01-01", "2025-01-05")
        assert "--re-observe" in str(code)

    def test_without_both_arguments_it_sweeps_nothing(self, run_command):
        code, _ = run_command(None, "2025-01-01")
        assert "usage:" in str(code)


class TestCompletenessIsReadOnly:
    """`--completeness` writes nothing and applies no migration: applying one freezes its checksum
    for good."""

    def test_without_the_ledger_it_says_so_and_does_not_fabricate_it(self, run_command, db_connection):
        code, _ = run_command(None, "--completeness", "2025-01-01", "2025-01-31")
        assert "boe_observations" in str(code)
        db_connection.rollback()
        with db_connection.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM information_schema.tables"
                " WHERE table_schema = 'public'"
            )
            assert cur.fetchone()[0] == 0

    def test_it_answers_the_same_on_a_session_that_allows_no_writes(
        self, conn, run_command, db_connection
    ):
        """PostgreSQL itself refuses, so any write, migration or INSERT, fails instead of going unseen."""
        db_connection.rollback()
        db_connection.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
        db_connection.commit()

        code, output = run_command(None, "--completeness", "2025-01-01", "2025-01-31")
        assert code != 0
        assert "31 days" in output.out
