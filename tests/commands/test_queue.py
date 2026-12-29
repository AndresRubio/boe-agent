"""The queue driver, `commands/queue.py`: what each subcommand prints, exits with and leaves
in `work_queue` and in the ledger.

No socket is opened: BDNS is the `FakeSource` of `test_sweep.py` and BOE the `FakeBoe` of
`test_sweep_boe.py`, both behind `httpx.MockTransport`. Results are read from the database, the
requests that reached the fake and the printed output, never from what the driver claims."""

from __future__ import annotations

import functools
import re
import sys
from datetime import date, datetime, timedelta, timezone

import httpx
import psycopg
import pytest

from tests.support.connections import UnclosableConnection, open_without_lock, does_not_open
from tests.support.event_log import captured
from tests.commands.test_sweep import (
    JANUARY_30,
    JANUARY_31,
    FEBRUARY_1,
    FEBRUARY_2,
    FakeSource,
    shift_page_1,
    source_with,
    observations,
    records,
)
from tests.commands.test_sweep_boe import THE_2ND, THE_3RD, FakeBoe

from boe_agent.commands import sweep, queue
from boe_agent.db import queue as db_queue
from boe_agent.db import redacted_pages
from boe_agent.domain.calendar import today_in_madrid
from boe_agent.sources import bdns
from boe_agent.network.client import STOPPED_BY_BLOCK, Client

pytestmark = pytest.mark.db

FEBRUARY_3 = date(2026, 2, 3)


def _cut_off(*day_windows: str):
    """An `alter` for `FakeSource` that cuts the transport on each of `day_windows`. `ConnectError`
    is not `IngestError`, and with `retries=1` the `Client` re-raises it at once."""

    def alter(recorded_request, body):
        if recorded_request.day_window in day_windows:
            raise httpx.ConnectError("")
        return body

    return alter


@pytest.fixture
def run_command(db_connection, monkeypatch, capsys):
    """Runs `queue._main` against an empty database, so that `enqueue` and `process` must apply the
    migrations themselves. The `Client` is replaced by one with a fake transport and `retries=1`,
    and the count of clients built shows a driver that builds more than one per process."""
    built: list[Client] = []

    def _run_it(source, *argv: str):
        def factory(*args, **kwargs):
            transport_double = (
                httpx.MockTransport(source.handler) if source is not None
                else TransportThatMustNotBeUsed()
            )
            client = Client(transport=transport_double, retries=1)
            built.append(client)
            return client

        # `state` opens with `connect_db` and the rest with `open_for_writing`; the other one raises, so that
        # a subcommand opening the wrong way is seen.
        if argv[:1] == ("state",):
            monkeypatch.setattr(queue, "open_for_writing", does_not_open("queue state opens with connect_db"))
            monkeypatch.setattr(queue, "connect_db", lambda: UnclosableConnection(db_connection))
        else:
            monkeypatch.setattr(queue, "open_for_writing", open_without_lock(db_connection))
            monkeypatch.setattr(
                queue, "connect_db", does_not_open("a subcommand that writes opens with open_for_writing")
            )
        monkeypatch.setattr(queue, "Client", factory)
        monkeypatch.setattr(sys, "argv", ["queue", *argv])
        built.clear()
        code: int | str | None = 0
        try:
            queue._main()
        except SystemExit as output:
            code = output.code
        captured = capsys.readouterr()
        return code, captured.out, captured.err, len(built)

    return _run_it


class TransportThatMustNotBeUsed(httpx.BaseTransport):
    """Raises if used: `enqueue` and `state` never reach the network."""

    def handle_request(self, request):
        raise AssertionError(f"the queue requested {request.url} and had no need to")


def _row(conn, source: str, day_window: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT state, attempts, last_error, available_at, claimed_at "
            "FROM work_queue WHERE source = %s AND day_window = %s",
            (source, day_window),
        )
        row = cur.fetchone()
        columns = [d.name for d in cur.description]
    conn.rollback()
    return None if row is None else dict(zip(columns, row, strict=True))


def _fail_earlier(conn, day_window: str, *, times: int, source: str = "bdns") -> None:
    """Queues `day_window` in the past and fails it `times` times, one day apart."""
    before = datetime(2025, 1, 1, tzinfo=timezone.utc)
    db_queue.enqueue(conn, source=source, day_windows=[day_window], now=before)
    conn.commit()
    for n in range(times):
        instant = before + timedelta(days=n)
        [job] = db_queue.claim(conn, source=source, now=instant)
        db_queue.fail(conn, job, error="earlier outage", now=instant)


def _client_of(source) -> Client:
    """The client of `run_command`, to call `process` and read the `Pass` it returns."""
    return Client(transport=httpx.MockTransport(source.handler), retries=1)


# ------------------------------------------------------------------ enqueue


class TestEnqueue:
    def test_it_applies_migrations_and_counts_new_ones_over_the_range(self, run_command, db_connection):
        code, out, _, clients = run_command(None, "enqueue", "bdns", "2026-01-30", "2026-02-01")

        assert code == 0
        assert "3/3 new, 0 already queued" in out
        assert clients == 0, "enqueue needs no HTTP client"
        for day_window in ("2026-01-30", "2026-01-31", "2026-02-01"):
            assert _row(db_connection, "bdns", day_window)["state"] == "pending"

    def test_an_overlapping_range_neither_duplicates_nor_resets(self, run_command, db_connection):
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-31")
        code, out, _, _ = run_command(None, "enqueue", "bdns", "2026-01-31", "2026-02-02")

        assert code == 0
        assert "2/3 new, 1 already queued" in out
        with db_connection.cursor() as cur:
            cur.execute("SELECT count(*) FROM work_queue WHERE source = 'bdns'")
            assert cur.fetchone()[0] == 4
        db_connection.rollback()


class TestReopen:
    def test_it_reopens_only_the_range_dead_letters_and_says_so_in_a_pair(
        self, run_command, db_connection
    ):
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-02-01")
        with db_connection.cursor() as cur:
            cur.execute(
                "UPDATE work_queue SET state = 'dead_letter', attempts = 5,"
                " last_error = 'x' WHERE source = 'bdns' AND day_window = '2026-01-30'"
            )
            cur.execute(
                "UPDATE work_queue SET state = 'done'"
                " WHERE source = 'bdns' AND day_window = '2026-01-31'"
            )
        db_connection.commit()

        code, out, _, clients = run_command(None, "reopen", "bdns", "2026-01-30", "2026-02-02")

        assert code == 0
        assert "1/4 reopened [days of the range]" in out
        assert clients == 0, "reopen needs no HTTP client"
        assert _row(db_connection, "bdns", "2026-01-30")["state"] == "pending"
        assert _row(db_connection, "bdns", "2026-01-30")["attempts"] == 0
        assert _row(db_connection, "bdns", "2026-01-31")["state"] == "done"
        assert _row(db_connection, "bdns", "2026-02-01")["state"] == "pending"
        # The day that was not queued is queued like any other.
        assert _row(db_connection, "bdns", "2026-02-02")["state"] == "pending"


class TestResweep:

    def test_on_an_untouched_database_it_applies_migrations_and_enqueues_the_range(
        self, run_command, db_connection
    ):
        code, out, _, clients = run_command(None, "resweep", "bdns", "2026-01-30", "2026-02-01")

        assert code == 0
        assert out.splitlines() == ["3/3 new, 0/3 rearmed [days of the range]"]
        assert clients == 0, "resweep needs no HTTP client"
        for day_window in ("2026-01-30", "2026-01-31", "2026-02-01"):
            assert _row(db_connection, "bdns", day_window)["state"] == "pending"

    def test_it_rearms_only_the_done_ones_of_the_range_and_says_so_in_one_line(
        self, run_command, db_connection
    ):
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-02-01")
        with db_connection.cursor() as cur:
            cur.execute(
                "UPDATE work_queue SET state = 'done', attempts = 2"
                " WHERE source = 'bdns' AND day_window = '2026-01-30'"
            )
            cur.execute(
                "UPDATE work_queue SET state = 'dead_letter', attempts = 5,"
                " last_error = 'x' WHERE source = 'bdns' AND day_window = '2026-01-31'"
            )
        db_connection.commit()

        code, out, _, clients = run_command(None, "resweep", "bdns", "2026-01-30", "2026-02-02")

        assert code == 0
        assert out.splitlines() == ["1/4 new, 1/4 rearmed [days of the range]"]
        assert clients == 0, "resweep needs no HTTP client"
        rearmed = _row(db_connection, "bdns", "2026-01-30")
        assert rearmed["state"] == "pending"
        assert rearmed["attempts"] == 0
        # `dead_letter` belongs to a person (`reopen`), not to the resweep.
        dead = _row(db_connection, "bdns", "2026-01-31")
        assert dead["state"] == "dead_letter"
        assert dead["attempts"] == 5
        assert _row(db_connection, "bdns", "2026-02-01")["state"] == "pending"
        assert _row(db_connection, "bdns", "2026-02-02")["state"] == "pending"

    def test_a_done_day_is_swept_again_and_with_enqueue_it_is_not(self, run_command, db_connection):
        """`enqueue` never asks for a `done` day again; `resweep` makes the next `process` probe it."""
        source = source_with((JANUARY_30,))
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-30")
        run_command(source, "process", "bdns")
        assert source.probes == ["2026-01-30"]

        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-30")
        _, out, _, _ = run_command(source, "process", "bdns")
        assert out.strip() == "nothing to process"
        assert source.probes == ["2026-01-30"]

        run_command(None, "resweep", "bdns", "2026-01-30", "2026-01-30")
        code, out, _, _ = run_command(source, "process", "bdns")

        assert code == 0, out
        assert out.splitlines()[0] == "bdns 2026-01-30: done (attempts 1)"
        assert source.probes == ["2026-01-30", "2026-01-30"]
        assert _row(db_connection, "bdns", "2026-01-30")["state"] == "done"
        # The second pass adds to the ledger, which only grows.
        ledger = [o for o in observations(db_connection) if o["day_window"] == "2026-01-30"]
        assert len(ledger) == 2


class TestMadridDay:
    """A day queued before it ends is probed half published, and a `done` BOE day is never asked
    again, so `enqueue`, `reopen` and `resweep` refuse a range ending today or later in Madrid."""

    @pytest.mark.usefixtures("migrated_connection")
    @pytest.mark.parametrize(
        "subcommand", [queue.enqueue, queue.reopen, queue.resweep],
        ids=["enqueue", "reopen", "resweep"],
    )
    def test_until_today_or_later_is_refused_and_until_yesterday_is_enqueued(
        self, db_connection, subcommand
    ):
        today, since = date(2026, 11, 11), date(2026, 11, 9)

        for until in (today, today + timedelta(days=1)):
            with pytest.raises(ValueError, match="has not ended in Madrid"):
                subcommand(db_connection, source="bdns", since=since, until=until, today=today)
            db_connection.rollback()
            assert _row(db_connection, "bdns", "2026-11-09") is None

        subcommand(db_connection, source="bdns", since=since, until=date(2026, 11, 10), today=today)
        assert _row(db_connection, "bdns", "2026-11-10")["state"] == "pending"

    @pytest.mark.usefixtures("migrated_connection")
    def test_without_today_it_reads_the_madrid_clock(self, db_connection):
        today = today_in_madrid()
        with pytest.raises(ValueError, match="has not ended in Madrid"):
            queue.enqueue(db_connection, source="bdns", since=today, until=today)


class TestReopenTemporary:
    """Only a `dead_letter` whose cause a retry can change comes back. The cause is read from the
    start of `last_error`."""

    @pytest.mark.usefixtures("migrated_connection")
    @pytest.mark.parametrize("temporary", [
        "ReadTimeout: read timed out; 1 of 1 days failed: 2026-01-30",
        "InvalidResponse: truncated body; 1 of 1 days failed: 2026-01-30",
    ], ids=["transport", "shape"])
    def test_it_reopens_a_temporary_cause_and_leaves_a_keyerror(self, db_connection, temporary):
        db_queue.enqueue(db_connection, source="bdns", day_windows=["2026-01-30", "2026-01-31", "2026-02-01"])
        with db_connection.cursor() as cur:
            for day_window, error in (("2026-01-30", temporary), ("2026-01-31", "KeyError: 'x'")):
                cur.execute(
                    "UPDATE work_queue SET state = 'dead_letter', attempts = 5,"
                    " last_error = %s WHERE source = 'bdns' AND day_window = %s",
                    (error, day_window),
                )
        db_connection.commit()

        reopening = queue.reopen_temporary(db_connection, source="bdns")

        assert reopening.reopened == (("2026-01-30", temporary),)
        assert reopening.staying == (("2026-01-31", "KeyError: 'x'"),)
        reopened = _row(db_connection, "bdns", "2026-01-30")
        assert (reopened["state"], reopened["attempts"], reopened["last_error"]) == ("pending", 0, None)
        assert _row(db_connection, "bdns", "2026-01-31")["state"] == "dead_letter"
        assert _row(db_connection, "bdns", "2026-02-01")["state"] == "pending"

    @pytest.mark.usefixtures("migrated_connection")
    def test_a_failed_one_with_a_transport_cause_is_not_touched(self, db_connection):
        """A `failed` row is claimed again when its wait expires; reopening it would skip the wait."""
        db_queue.enqueue(db_connection, source="bdns", day_windows=["2026-01-30"])
        error = "ReadTimeout: read timed out; 1 of 1 days failed: 2026-01-30"
        with db_connection.cursor() as cur:
            cur.execute(
                "UPDATE work_queue SET state = 'failed', attempts = 2,"
                " last_error = %s WHERE source = 'bdns' AND day_window = '2026-01-30'",
                (error,),
            )
        db_connection.commit()

        reopening = queue.reopen_temporary(db_connection, source="bdns")

        assert reopening.reopened == ()
        assert reopening.staying == ()
        row = _row(db_connection, "bdns", "2026-01-30")
        assert (row["state"], row["attempts"], row["last_error"]) == ("failed", 2, error)

    def test_the_temporary_causes_are_shape_and_transport(self):
        assert {"InvalidResponse", "TransportError", "ConnectError", "ReadTimeout"} <= queue.TEMPORARY_CAUSES
        assert queue.TEMPORARY_CAUSES.isdisjoint(
            {"WAFBlock", "ExpectedAbsence", "StoppedClient", "UnreadableSummary", "KeyError"}
        )


# ----------------------------------------------------------- process


class TestProcessBdns:
    def test_a_day_that_shifts_mid_pass_stays_failed_and_not_done(
        self, run_command, db_connection, monkeypatch
    ):
        """A day whose pages shift during the sweep must not be closed `done`: it keeps its reason in
        `last_error` and is retried."""
        monkeypatch.setattr(
            sweep, "sweep_range", functools.partial(sweep.sweep_range, page_size=2)
        )
        source = source_with((JANUARY_31,))
        source.alter = shift_page_1(JANUARY_31.isoformat())
        run_command(None, "enqueue", "bdns", "2026-01-31", "2026-01-31")

        code, out, _, _ = run_command(source, "process", "bdns")

        assert out.splitlines()[0].startswith("bdns 2026-01-31: failed")
        assert code == 1
        row = _row(db_connection, "bdns", "2026-01-31")
        assert row["state"] == "failed"
        assert "same record" in row["last_error"]
        ledger = [o for o in observations(db_connection) if o["day_window"] == "2026-01-31"]
        assert [o["action"] for o in ledger] == ["failure"]

    def test_a_clean_day_done_and_a_cut_one_failed_with_its_reason(
        self, run_command, db_connection
    ):
        source = source_with((JANUARY_30, JANUARY_31))
        source.alter = _cut_off(JANUARY_31.isoformat())
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-31")

        code, out, _, clients = run_command(source, "process", "bdns")

        lines = out.splitlines()
        assert lines[0] == "bdns 2026-01-30: done (attempts 1)"
        m = re.fullmatch(
            r"bdns 2026-01-31: failed, available (\S+) \(attempts 1\)", lines[1]
        )
        assert m is not None, lines[1]
        assert code == 1, "a failed day leaves the exit code at 1"
        assert clients == 1, "one Client per process, not one per day"

        # The clean day: `done` in the queue and its row in the ledger, which only `sweep_range` can
        # have written, and the probe reached the source.
        done = _row(db_connection, "bdns", "2026-01-30")
        assert done["state"] == "done"
        assert done["last_error"] is None
        assert done["claimed_at"] is None
        ledger = [o for o in observations(db_connection) if o["day_window"] == "2026-01-30"]
        assert [o["action"] for o in ledger] == ["ingested"]
        assert ledger[0]["total_elements"] == 5
        assert "2026-01-30" in source.probes

        # The cut day: `failed`, one attempt, the sweep's exit reason in `last_error`, and the
        # printed time is the row's.
        failed = _row(db_connection, "bdns", "2026-01-31")
        assert failed["state"] == "failed"
        assert failed["attempts"] == 1
        assert "days failed: 2026-01-31" in failed["last_error"]
        assert "recorded as failed in the ledger: 2026-01-31" in failed["last_error"]
        assert datetime.fromisoformat(m.group(1)) == failed["available_at"]
        # The ledger has its `failure` with the transport diagnosis.
        ledger = [o for o in observations(db_connection) if o["day_window"] == "2026-01-31"]
        assert [o["action"] for o in ledger] == ["failure"]
        assert "ConnectError" in ledger[0]["error"]

        # The breakdown of the processed windows, then what the queue has unclosed: the cut day,
        # waiting.
        assert lines[2] == (
            "pending: 0/2 [processed windows]; "
            "in_progress: 0/2 [processed windows]; "
            "done: 1/2 [processed windows]; "
            "failed: 1/2 [processed windows]; "
            "dead_letter: 0/2 [processed windows]; "
            f"{db_queue.NOT_QUEUED}: 0/2 [processed windows]"
        )
        assert lines[3] == "nothing claimable: 1/1 failed, 0/1 in_progress, 0/1 dead_letter [unclosed days of bdns]"
        assert lines[4].startswith("  2026-01-31 failed (attempts 1): available ")

    def test_a_waiting_failed_one_is_not_claimed_and_the_output_names_it(
        self, run_command, db_connection
    ):
        """A queue with a stuck day must not exit 0: nothing is requested, the last lines name what is
        unclosed and the exit code is 1."""
        source = source_with((JANUARY_30,))
        source.alter = _cut_off(JANUARY_30.isoformat())
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-30")
        run_command(source, "process", "bdns")
        probes = len(source.probes)

        code, out, _, _ = run_command(source, "process", "bdns")

        assert code == 1
        lines = out.splitlines()
        assert lines[0] == "nothing claimable: 1/1 failed, 0/1 in_progress, 0/1 dead_letter [unclosed days of bdns]"
        assert lines[1].startswith("  2026-01-30 failed (attempts 1): available ")
        assert len(source.probes) == probes, "nothing was requested from the source"

        with _client_of(source) as client:
            pass_run = queue.process(db_connection, client, source="bdns", maximum=None)
        assert pass_run.clean is False
        assert pass_run.closed == ()
        assert [(f.day_window, f.state, f.claimable) for f in pass_run.unclosed] == [
            ("2026-01-30", "failed", False)
        ]

    def test_all_done_exits_0(self, run_command, db_connection):
        source = source_with((JANUARY_30, JANUARY_31))
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-31")

        code, out, _, _ = run_command(source, "process", "bdns")

        assert code == 0, out
        assert "bdns 2026-01-30: done (attempts 1)" in out
        assert "bdns 2026-01-31: done (attempts 1)" in out
        assert "done: 2/2 [processed windows]" in out

    def test_an_empty_queue_exits_0_with_nothing_to_process(self, run_command, db_connection):
        """On an empty database `process` applies the migrations, finds nothing and requests nothing."""
        code, out, _, _ = run_command(FakeSource(), "process", "bdns")

        assert code == 0
        assert out.strip() == "nothing to process"

    @pytest.mark.usefixtures("migrated_connection")
    def test_the_fifth_failure_is_dead_letter_and_exits_1(self, run_command, db_connection):
        _fail_earlier(db_connection, "2026-01-30", times=db_queue.MAX_ATTEMPTS - 1)

        source = source_with((JANUARY_30,))
        source.alter = _cut_off(JANUARY_30.isoformat())
        code, out, _, _ = run_command(source, "process", "bdns")

        assert code == 1
        assert out.splitlines()[0] == "bdns 2026-01-30: dead_letter (attempts 5)"
        row = _row(db_connection, "bdns", "2026-01-30")
        assert row["state"] == "dead_letter"
        assert row["attempts"] == db_queue.MAX_ATTEMPTS

    def test_a_hard_stop_returns_the_day_without_using_an_attempt_and_propagates(
        self, run_command, db_connection, monkeypatch
    ):
        """Counting the attempt would end a hard stop by exhaustion on the fifth run. The day goes back
        to `pending` and the exception leaves the process as it is."""
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-30")

        def fail(conn, client, *, since, until, **rest):
            raise redacted_pages.AlteredContent("bytes that were not hashed")

        monkeypatch.setattr(sweep, "sweep_range", fail)
        with pytest.raises(redacted_pages.AlteredContent):
            run_command(FakeSource(), "process", "bdns")

        row = _row(db_connection, "bdns", "2026-01-30")
        assert row["state"] == "pending"
        assert row["attempts"] == 0
        assert row["last_error"] is None
        assert row["claimed_at"] is None

    def test_a_person_in_l0_returns_the_day_and_leaks_the_person_to_no_text(
        self, run_command, db_connection, monkeypatch, capsys
    ):
        """With the scope filter off, the real guard fires on an invented person at position 2 of page
        0. Neither the masked NIF nor the name reaches the row, the exception or the output."""
        monkeypatch.setattr(
            bdns, "filter_natural_persons", lambda records_: (records_, 0)
        )
        with_person = records(JANUARY_30, 4)
        with_person[2] = {**with_person[2], "beneficiario": "****1234* INVENTED NAME"}
        source = FakeSource({JANUARY_30.isoformat(): with_person})
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-30")

        with pytest.raises(redacted_pages.NaturalPersonInL0) as info:
            run_command(source, "process", "bdns")
        output = capsys.readouterr().out

        row = _row(db_connection, "bdns", "2026-01-30")
        assert (row["state"], row["attempts"], row["last_error"]) == ("pending", 0, None)
        assert "page 0" in str(info.value)
        assert "position 2" in str(info.value)
        assert "bdns 2026-01-30: pending, returned without spending an attempt" in output
        for text in (str(info.value), output):
            assert "****1234*" not in text
            assert "INVENTED NAME" not in text

    def test_an_unexpected_sweep_error_fails_the_day_and_goes_on_to_the_next(
        self, run_command, db_connection, monkeypatch
    ):
        """A poisoned day must not stay `in_progress` and be claimed first in every run: its work is
        rolled back, the attempt is recorded and the next day is claimed."""
        original = sweep.sweep_range

        def poisoned(conn, client, *, since, until, **rest):
            if since == JANUARY_30:
                raise KeyError("a key the sweep did not expect")
            return original(conn, client, since=since, until=until, **rest)

        monkeypatch.setattr(sweep, "sweep_range", poisoned)
        source = source_with((JANUARY_30, JANUARY_31))
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-31")

        code, out, _, _ = run_command(source, "process", "bdns")

        assert code == 1
        poisoned_row = _row(db_connection, "bdns", "2026-01-30")
        assert poisoned_row["state"] == "failed"
        assert poisoned_row["attempts"] == 1
        assert poisoned_row["last_error"] == "KeyError: 'a key the sweep did not expect'"
        assert _row(db_connection, "bdns", "2026-01-31")["state"] == "done"
        assert "bdns 2026-01-31: done (attempts 1)" in out

    def test_a_probe_cut_puts_its_cause_at_the_start_of_the_last_error(
        self, run_command, db_connection
    ):
        """`reopen_temporary` reads the cause from the start of `last_error`."""
        source = source_with((JANUARY_30,))
        source.alter = _cut_off(JANUARY_30.isoformat())
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-30")

        run_command(source, "process", "bdns")

        error = _row(db_connection, "bdns", "2026-01-30")["last_error"]
        assert error.startswith("ConnectError: ; ")
        assert "days failed: 2026-01-30" in error

    @pytest.mark.usefixtures("migrated_connection")
    def test_a_block_on_day_2_of_3_returns_the_day_and_stops_the_pass(
        self, db_connection, capsys
    ):
        """Day 1 stays `done`; day 2, where the probe was blocked, goes back to `pending` without
        spending an attempt and with its `failure` row in the ledger; day 3 is not requested."""
        db_queue.enqueue(db_connection, source="bdns", day_windows=["2026-01-30", "2026-01-31", "2026-02-01"])
        db_connection.commit()

        def alter(recorded_request, body):
            if recorded_request.day_window == "2026-01-31":
                return httpx.Response(200, content=b"<html>Rejected</html>")
            return body

        source = source_with((JANUARY_30, JANUARY_31, FEBRUARY_1))
        source.alter = alter
        with _client_of(source) as client:
            pass_run = queue.process(db_connection, client, source="bdns", maximum=None)

        assert pass_run.stop is not None
        assert pass_run.stop.reason == STOPPED_BY_BLOCK
        assert pass_run.closed == (("2026-01-30", "done"),)
        assert pass_run.returned == ("2026-01-31",)
        assert pass_run.clean is False
        assert source.probes == ["2026-01-30", "2026-01-31"]
        assert _row(db_connection, "bdns", "2026-01-30")["state"] == "done"
        returned = _row(db_connection, "bdns", "2026-01-31")
        assert (returned["state"], returned["attempts"]) == ("pending", 0)
        assert _row(db_connection, "bdns", "2026-02-01")["state"] == "pending"
        ledger = [o for o in observations(db_connection) if o["day_window"] == "2026-01-31"]
        assert [o["action"] for o in ledger] == ["failure"]
        assert "client stopped: blocked; " in capsys.readouterr().out

    @pytest.mark.usefixtures("migrated_connection")
    def test_a_client_that_was_already_stopped_does_not_leave_the_pass_clean(self, db_connection):
        """The client cannot request, so `process` cannot exit 0 even on an empty queue."""
        with _client_of(source_with(())) as client:
            client._stop_run(STOPPED_BY_BLOCK, "https://example.test/path")
            pass_run = queue.process(db_connection, client, source="bdns", maximum=None)

        assert pass_run.stop is not None
        assert (pass_run.closed, pass_run.returned, pass_run.unclosed) == ((), (), ())
        assert pass_run.clean is False

    @pytest.mark.usefixtures("migrated_connection")
    def test_a_sweep_that_stops_the_client_and_then_raises_returns_the_day(
        self, db_connection, monkeypatch
    ):
        """The stopped client wins over the exception: the day is returned, not failed."""
        db_queue.enqueue(db_connection, source="bdns", day_windows=["2026-01-30"])
        db_connection.commit()

        def stops_and_blows_up(conn, client, *, since, until, **rest):
            client._stop_run(STOPPED_BY_BLOCK, "https://example.test/path")
            raise RuntimeError("after the block")

        monkeypatch.setattr(sweep, "sweep_range", stops_and_blows_up)
        with _client_of(source_with(())) as client:
            pass_run = queue.process(db_connection, client, source="bdns", maximum=None)

        assert pass_run.returned == ("2026-01-30",)
        assert pass_run.closed == ()
        row = _row(db_connection, "bdns", "2026-01-30")
        assert (row["state"], row["attempts"], row["last_error"]) == ("pending", 0, None)

    @pytest.mark.usefixtures("migrated_connection")
    def test_a_returned_day_logs_the_attempts_it_already_had(self, db_connection):
        """The event says what the printed line says: for a returned day, the failures it already had."""
        _fail_earlier(db_connection, "2026-01-30", times=2)
        source = source_with((JANUARY_30,))
        source.alter = lambda recorded_request, body: httpx.Response(200, content=b"<html>Rejected</html>")

        with captured() as events, _client_of(source) as client:
            queue.process(db_connection, client, source="bdns", maximum=None)

        [job] = events.named("queue.job")
        assert job["state"] == "pending"
        assert job["attempts"] == 2
        assert _row(db_connection, "bdns", "2026-01-30")["attempts"] == 2

    @pytest.mark.usefixtures("migrated_connection")
    def test_with_a_window_it_processes_only_its_days_and_judges_none_outside(self, db_connection):
        """A run with a window claims only inside it, and unclosed days outside do not fail it."""
        db_queue.enqueue(db_connection, source="bdns", day_windows=["2026-01-30", "2026-01-31"])
        db_connection.commit()
        source = source_with((JANUARY_30, JANUARY_31))

        with _client_of(source) as client:
            pass_run = queue.process(
                db_connection, client, source="bdns", maximum=None,
                since=JANUARY_31, until=JANUARY_31,
            )

        assert pass_run.closed == (("2026-01-31", "done"),)
        assert source.probes == ["2026-01-31"]
        assert _row(db_connection, "bdns", "2026-01-30")["state"] == "pending"
        assert pass_run.unclosed == ()
        assert pass_run.clean is True


class TestMax:
    def test_it_processes_at_most_n_and_leaves_the_rest_pending(self, run_command, db_connection):
        source = source_with((JANUARY_30, JANUARY_31, FEBRUARY_1))
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-02-01")

        code, out, _, _ = run_command(source, "process", "bdns", "--max", "2")

        assert code == 0
        lines = [line for line in out.splitlines() if line.startswith("bdns ")]
        assert lines == [
            "bdns 2026-01-30: done (attempts 1)",
            "bdns 2026-01-31: done (attempts 1)",
        ]
        assert "2026-02-01" not in source.probes
        assert _row(db_connection, "bdns", "2026-02-01")["state"] == "pending"

    @pytest.mark.parametrize("value", ["0", "-1", "two"])
    def test_a_non_positive_max_claims_nothing(
        self, run_command, db_connection, value
    ):
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-30")

        code, _, _, _ = run_command(None, "process", "bdns", "--max", value)

        assert code not in (0, None)
        assert _row(db_connection, "bdns", "2026-01-30")["state"] == "pending"


# ------------------------------------------- process until stopped

FIVE_DAYS = (JANUARY_30, JANUARY_31, FEBRUARY_1, FEBRUARY_2, FEBRUARY_3)


def _enqueue_five_days(conn) -> None:
    db_queue.enqueue(conn, source="bdns", day_windows=[d.isoformat() for d in FIVE_DAYS])
    conn.commit()


@pytest.mark.usefixtures("migrated_connection")
class TestStopAfterFailures:
    """Three days in a row closed `failed` or `dead_letter` cut the pass, so that a source outage
    does not spend one attempt on every day of the window."""

    def test_after_three_failed_days_in_a_row_the_pass_is_cut(self, db_connection, capsys):
        _enqueue_five_days(db_connection)
        source = source_with(FIVE_DAYS)
        source.alter = _cut_off(*(d.isoformat() for d in FIVE_DAYS))

        with _client_of(source) as client:
            pass_run = queue.process(
                db_connection, client, source="bdns", maximum=None, stop_after_failures=3
            )

        for day in FIVE_DAYS[:3]:
            row = _row(db_connection, "bdns", day.isoformat())
            assert (row["state"], row["attempts"]) == ("failed", 1), day
        for day in FIVE_DAYS[3:]:
            row = _row(db_connection, "bdns", day.isoformat())
            assert (row["state"], row["attempts"]) == ("pending", 0), day
        assert {p.day_window for p in source.requests} == {
            "2026-01-30", "2026-01-31", "2026-02-01"
        }
        assert pass_run.cut_off is True
        assert pass_run.clean is False
        assert pass_run.unclosed == (), "a cut-off pass does not read what is left"
        assert "pass cut off after 3 failed days in a row" in capsys.readouterr().out

    def test_a_done_day_resets_the_count(self, db_connection):
        _enqueue_five_days(db_connection)
        source = source_with(FIVE_DAYS)
        source.alter = _cut_off(
            *(d.isoformat() for d in (JANUARY_30, JANUARY_31, FEBRUARY_2, FEBRUARY_3))
        )

        with _client_of(source) as client:
            pass_run = queue.process(
                db_connection, client, source="bdns", maximum=None, stop_after_failures=3
            )

        assert [state for _, state in pass_run.closed] == [
            "failed", "failed", "done", "failed", "failed"
        ]
        assert pass_run.cut_off is False

    def test_a_returned_day_does_not_count_in_the_streak(self, db_connection):
        """Two cut days and a block on the third do not complete a streak of three. Whether the block
        resets the streak cannot be seen: a day is only returned when the pass is ending."""
        _enqueue_five_days(db_connection)
        cut = _cut_off(JANUARY_30.isoformat(), JANUARY_31.isoformat())

        def alter(recorded_request, body):
            if recorded_request.day_window == FEBRUARY_1.isoformat():
                return httpx.Response(200, content=b"<html>Rejected</html>")
            return cut(recorded_request, body)

        source = source_with(FIVE_DAYS)
        source.alter = alter
        with _client_of(source) as client:
            pass_run = queue.process(
                db_connection, client, source="bdns", maximum=None, stop_after_failures=3
            )

        assert pass_run.closed == (("2026-01-30", "failed"), ("2026-01-31", "failed"))
        assert pass_run.returned == ("2026-02-01",)
        assert pass_run.stop is not None
        assert pass_run.stop.reason == STOPPED_BY_BLOCK
        assert pass_run.cut_off is False

    def test_without_stop_after_failures_nothing_changes(self, db_connection):
        _enqueue_five_days(db_connection)
        source = source_with(FIVE_DAYS)
        source.alter = _cut_off(*(d.isoformat() for d in FIVE_DAYS))

        with _client_of(source) as client:
            pass_run = queue.process(db_connection, client, source="bdns", maximum=None)

        assert [state for _, state in pass_run.closed] == ["failed"] * 5
        assert pass_run.cut_off is False

    @pytest.mark.parametrize("value", [0, -1])
    def test_stop_after_failures_below_one_is_refused(self, db_connection, value):
        _enqueue_five_days(db_connection)
        source = source_with(FIVE_DAYS)

        with _client_of(source) as client, pytest.raises(ValueError, match="stop_after_failures"):
            queue.process(
                db_connection, client, source="bdns", maximum=None, stop_after_failures=value
            )

        assert source.requests == []
        assert _row(db_connection, "bdns", "2026-01-30")["state"] == "pending"


def _leave_in_progress(conn, source: str, day_window: str, *, previous_failures: int = 0) -> None:
    """Leaves `day_window` `in_progress` with `previous_failures` recorded, as a process that claimed
    it and died would."""
    _fail_earlier(conn, day_window, times=previous_failures, source=source)
    [job] = db_queue.claim(conn, source=source)
    assert job.day_window == day_window


@pytest.mark.usefixtures("migrated_connection")
class TestCloseOrphans:
    """Under the run lock no live process owns an `in_progress` row, so each one costs an attempt."""

    def test_close_orphans_fails_the_day_in_progress_with_one_attempt(self, db_connection):
        _leave_in_progress(db_connection, "bdns", "2026-01-30")
        _leave_in_progress(db_connection, "boe", "2026-01-30")

        closed = queue.close_orphans(db_connection, source="bdns")

        assert closed == ("2026-01-30",)
        row = _row(db_connection, "bdns", "2026-01-30")
        assert (row["state"], row["attempts"]) == ("failed", 1)
        assert row["last_error"].startswith(f"{queue.INTERRUPTED_CAUSE}: ")
        assert row["claimed_at"] is None
        foreign = _row(db_connection, "boe", "2026-01-30")
        assert (foreign["state"], foreign["attempts"], foreign["last_error"]) == ("in_progress", 0, None)

    def test_with_no_rows_in_progress_it_does_nothing(self, db_connection):
        db_queue.enqueue(db_connection, source="bdns", day_windows=["2026-01-30", "2026-01-31"])
        db_connection.commit()

        assert queue.close_orphans(db_connection, source="bdns") == ()
        assert _row(db_connection, "bdns", "2026-01-30")["state"] == "pending"

    def test_it_returns_the_days_in_order(self, db_connection):
        db_queue.enqueue(db_connection, source="bdns", day_windows=["2026-01-30", "2026-01-31"])
        db_connection.commit()
        db_queue.claim(db_connection, source="bdns", n=2)

        assert queue.close_orphans(db_connection, source="bdns") == ("2026-01-30", "2026-01-31")

    def test_fifth_orphan_stays_dead_letter_and_the_weekly_reopen_leaves_it(
        self, db_connection
    ):
        _leave_in_progress(db_connection, "bdns", "2026-01-30", previous_failures=4)

        assert queue.close_orphans(db_connection, source="bdns") == ("2026-01-30",)
        row = _row(db_connection, "bdns", "2026-01-30")
        assert (row["state"], row["attempts"]) == ("dead_letter", db_queue.MAX_ATTEMPTS)

        reopening = queue.reopen_temporary(db_connection, source="bdns")

        assert reopening.reopened == ()
        assert [day_window for day_window, _ in reopening.staying] == ["2026-01-30"]
        assert _row(db_connection, "bdns", "2026-01-30")["state"] == "dead_letter"
        assert queue.INTERRUPTED_CAUSE not in queue.TEMPORARY_CAUSES
        assert queue.cause_name(row["last_error"]) == queue.INTERRUPTED_CAUSE


class TestProcessBoe:
    def test_a_complete_day_ends_done_with_its_observation(self, run_command, db_connection):
        source = FakeBoe()
        source.publishes(THE_2ND, 2)
        run_command(None, "enqueue", "boe", "2025-01-02", "2025-01-02")

        code, out, _, _ = run_command(source, "process", "boe")

        assert code == 0, out
        assert out.splitlines()[0] == "boe 2025-01-02: done (attempts 1)"
        assert _row(db_connection, "boe", "2025-01-02")["state"] == "done"
        with db_connection.cursor() as cur:
            cur.execute("SELECT day_window, outcome FROM boe_observations")
            assert cur.fetchall() == [("2025-01-02", "complete")]
        db_connection.rollback()
        assert source.requested_summaries == ["2025-01-02"]

    def test_a_cut_day_ends_failed(self, run_command, db_connection):
        source = FakeBoe()
        source.network_cut(THE_2ND)
        run_command(None, "enqueue", "boe", "2025-01-02", "2025-01-02")

        code, out, _, _ = run_command(source, "process", "boe")

        assert code == 1
        assert out.splitlines()[0].startswith("boe 2025-01-02: failed, available ")
        row = _row(db_connection, "boe", "2025-01-02")
        assert row["state"] == "failed"
        assert "recorded as failed in the ledger: 2025-01-02" in row["last_error"]


    def test_a_non_json_summary_fails_the_day_as_invalid_response_and_goes_on(
        self, run_command, db_connection
    ):
        """The day does not bring the process down: it is `failed` with its cause at the start of
        `last_error`, and the next day is processed."""
        source = FakeBoe()
        source.not_json(THE_2ND)
        source.publishes(THE_3RD, 1)
        run_command(None, "enqueue", "boe", "2025-01-02", "2025-01-03")

        code, _, _, _ = run_command(source, "process", "boe")

        assert code == 1
        row = _row(db_connection, "boe", "2025-01-02")
        assert row["state"] == "failed"
        assert row["last_error"].startswith(
            "InvalidResponse: the BOE summary of 2025-01-02 is not JSON"
        )
        assert _row(db_connection, "boe", "2025-01-03")["state"] == "done"
        assert source.requested_summaries == ["2025-01-02", "2025-01-03"]

    def test_an_unreadable_summary_fails_the_day_under_the_queue_and_goes_on(self, run_command, db_connection):
        """`UnreadableSummary` aborts a `sweep_boe` run by hand; under the queue it is one more failed
        attempt."""
        source = FakeBoe()
        source.unreadable(THE_2ND)
        source.publishes(THE_3RD, 1)
        run_command(None, "enqueue", "boe", "2025-01-02", "2025-01-03")

        code, _, _, _ = run_command(source, "process", "boe")

        assert code == 1
        assert _row(db_connection, "boe", "2025-01-02")["last_error"].startswith("UnreadableSummary: ")
        assert _row(db_connection, "boe", "2025-01-03")["state"] == "done"


class TestEventLog:
    """Each day that leaves the queue logs a `queue.job` with its closing state and, if it failed,
    the reason that goes to its row."""

    def test_a_done_day_is_info_and_a_failed_one_is_warning_with_its_row_reason(
        self, run_command, db_connection
    ):
        source = source_with((JANUARY_30, JANUARY_31))
        source.alter = _cut_off(JANUARY_31.isoformat())
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-31")

        with captured() as events:
            run_command(source, "process", "bdns")

        jobs = events.named("queue.job")
        assert [t["day_window"] for t in jobs] == ["2026-01-30", "2026-01-31"]
        assert {t["source"] for t in jobs} == {"bdns"}

        done, failed = jobs
        assert (done["level"], done["state"]) == ("INFO", "done")
        assert done["attempts"] == 1
        assert done["error"] is None
        assert done["seconds"] >= 0

        assert (failed["level"], failed["state"]) == ("WARNING", "failed")
        assert failed["attempts"] == 1
        row = _row(db_connection, "bdns", "2026-01-31")
        # The event's reason is the row's, with the reasons joined by "; ".
        assert failed["error"] == row["last_error"]
        assert "days failed: 2026-01-31" in failed["error"]
        assert "; " in failed["error"]

    @pytest.mark.usefixtures("migrated_connection")
    def test_the_fifth_failure_is_logged_as_dead_letter_at_error(self, run_command, db_connection):
        _fail_earlier(db_connection, "2026-01-30", times=db_queue.MAX_ATTEMPTS - 1)
        source = source_with((JANUARY_30,))
        source.alter = _cut_off(JANUARY_30.isoformat())

        with captured() as events:
            run_command(source, "process", "bdns")

        [job] = events.named("queue.job")
        assert job["level"] == "ERROR"
        assert job["state"] == "dead_letter"
        assert job["attempts"] == db_queue.MAX_ATTEMPTS
        assert "recorded as failed in the ledger: 2026-01-30" in job["error"]

    def test_a_hard_stop_is_logged_pending_with_its_text_before_propagating(
        self, run_command, db_connection, monkeypatch
    ):
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-30")

        def fail(conn, client, *, since, until, **rest):
            raise redacted_pages.AlteredContent("bytes that were not hashed")

        monkeypatch.setattr(sweep, "sweep_range", fail)
        with captured() as events:
            with pytest.raises(redacted_pages.AlteredContent):
                run_command(FakeSource(), "process", "bdns")

        [job] = events.named("queue.job")
        assert (job["level"], job["state"]) == ("WARNING", "pending")
        assert job["day_window"] == "2026-01-30"
        assert job["error"] == "AlteredContent: bytes that were not hashed"

    def test_a_psycopg_error_carries_its_message_to_neither_event_nor_row(
        self, run_command, db_connection, monkeypatch
    ):
        """A psycopg message can quote a row (`DETAIL: Failing row contains`) or the DSN. The day fails
        with the class and the SQLSTATE, the same text in the row and in the event."""
        marker = "Failing row contains (MUST-NOT-APPEAR)"
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-30")

        def fail(conn, client, *, since, until, **rest):
            raise psycopg.errors.CheckViolation(marker)

        monkeypatch.setattr(sweep, "sweep_range", fail)
        with captured() as events:
            run_command(FakeSource(), "process", "bdns")

        [job] = events.named("queue.job")
        row = _row(db_connection, "bdns", "2026-01-30")
        assert job["error"] == "CheckViolation (sqlstate 23514)"
        assert row["last_error"] == job["error"]
        assert "MUST-NOT-APPEAR" not in events.text
        assert "MUST-NOT-APPEAR" not in row["last_error"]

    def test_a_psycopg_error_without_sqlstate_carries_only_the_class(self):
        assert queue.failure_text(psycopg.OperationalError("host=db password=x")) == "OperationalError"

    @pytest.mark.parametrize(("last_error", "route_class"), [
        ("CheckViolation (sqlstate 23514)", "CheckViolation"),
        ("KeyError: 'name (x)'", "KeyError"),
        ("OperationalError", "OperationalError"),
        (None, ""),
    ])
    def test_the_error_class_drops_the_message_and_the_sqlstate(self, last_error, route_class):
        """The class alone, from the output of both `describe` and `failure_text`."""
        assert queue.error_class(last_error) == route_class

    def test_a_boe_day_carries_its_source(self, run_command, db_connection):
        source = FakeBoe()
        source.publishes(THE_2ND, 2)
        run_command(None, "enqueue", "boe", "2025-01-02", "2025-01-02")

        with captured() as events:
            run_command(source, "process", "boe")

        [job] = events.named("queue.job")
        assert (job["source"], job["day_window"]) == ("boe", "2025-01-02")
        assert (job["level"], job["state"]) == ("INFO", "done")


class TestCapPerSource:
    def test_the_worst_measured_day_fits_with_every_request_sent_three_times(self):
        """Measured on 5433 on 2026-11-11: the largest BDNS day is 2025-11-03 with 220 pages plus the
        probe, the largest BOE day 2025-12-19 with 168 documents including its summary. Each must fit
        with every request sent three times (`retries=3`)."""
        assert set(queue.CAP_PER_SOURCE) == {"bdns", "boe"}
        assert 3 * 221 < queue.CAP_PER_SOURCE["bdns"]
        assert 3 * 168 < queue.CAP_PER_SOURCE["boe"]


# ----------------------------------------------------------- state


class TestStatus:

    def test_it_prints_the_six_groups_over_the_range_and_the_companion(
        self, run_command, db_connection
    ):
        run_command(None, "enqueue", "bdns", "2026-01-30", "2026-01-31")
        run_command(source_with((JANUARY_30, JANUARY_31)), "process", "bdns", "--max", "1")

        code, out, _, clients = run_command(None, "state", "bdns", "2026-01-29", "2026-01-31")

        assert code == 0
        assert clients == 0
        assert out.splitlines() == [
            "pending: 1/3 [days of the range]",
            "in_progress: 0/3 [days of the range]",
            "done: 1/3 [days of the range]",
            "failed: 0/3 [days of the range]",
            "dead_letter: 0/3 [days of the range]",
            f"{db_queue.NOT_QUEUED}: 1/3 [days of the range]",
            "grants/days in dead_letter: 0/2 = 0.000%  [queued BDNS days]",
        ]

    def test_boe_reads_the_contracts_companion(self, run_command, db_connection):
        run_command(None, "enqueue", "boe", "2025-01-02", "2025-01-02")

        code, out, _, _ = run_command(None, "state", "boe", "2025-01-02", "2025-01-02")

        assert code == 0
        assert out.splitlines()[-1] == (
            "contracts/days in dead_letter: 0/1 = 0.000%  [queued BOE days]"
        )

    @pytest.mark.usefixtures("migrated_connection")
    def test_it_applies_no_migrations(self, db_connection, monkeypatch):
        """`state` takes no lock and applies no migration. It drives `_main` without `run_command`,
        whose double of `open_for_writing` would hide `_broken`."""

        def _broken(*args, **kwargs):
            raise AssertionError("queue state must not open with open_for_writing")

        monkeypatch.setattr(queue, "connect_db", lambda: UnclosableConnection(db_connection))
        monkeypatch.setattr(queue, "open_for_writing", _broken)
        monkeypatch.setattr(sys, "argv", ["queue", "state", "bdns", "2025-01-01", "2025-01-02"])
        queue._main()  # no SystemExit: `state` exits 0


# --------------------------------------------------------------- usage


class TestUsage:
    @pytest.mark.parametrize(
        "argv",
        [
            [],
            ["enqueue"],
            ["enqueue", "bdns_calls", "2025-01-01", "2025-01-02"],
            ["enqueue", "bdns", "2025-01-01"],
            ["process"],
            ["process", "bdns", "--max"],
            ["process", "bdns", "--maximum", "3"],
            ["state", "boe"],
            ["delete", "bdns", "2025-01-01", "2025-01-02"],
            ["reopen", "bdns", "2025-01-01"],
            ["resweep", "bdns", "2025-01-01"],
            ["resweep", "bdns", "2025-01-01", "2025-02-30"],
            ["resweep", "bdns_calls", "2025-01-01", "2025-01-02"],
            ["resweep", "bdns", "--max", "3"],
        ],
    )
    def test_a_malformed_usage_does_not_open_the_database(self, monkeypatch, argv):
        def _no(*args, **kwargs):
            raise AssertionError("a malformed usage cannot open the database")

        monkeypatch.setattr(queue, "connect_db", _no)
        monkeypatch.setattr(queue, "open_for_writing", _no)
        monkeypatch.setattr(sys, "argv", ["queue", *argv])
        with pytest.raises(SystemExit) as info:
            queue._main()
        assert "usage:" in str(info.value.code)

    def test_the_usage_names_resweep_among_those_applying_migrations(self, monkeypatch):
        monkeypatch.setattr(sys, "argv", ["queue"])
        with pytest.raises(SystemExit) as info:
            queue._main()
        usage = str(info.value.code)
        assert "python -m boe_agent.commands.queue resweep bdns|boe YYYY-MM-DD YYYY-MM-DD" in usage
        assert "reopen and resweep apply the pending migrations" in usage
