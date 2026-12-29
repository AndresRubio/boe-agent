"""The BDNS day sweep: one cheap probe per day, compared against what L0 holds, and only the
days that changed are paged again.

Results are read from effects (rows of `l0_pages`, HTTP requests counted one by one, rows of
the ledger), never from the summary the function under test returns."""

import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import NamedTuple

import httpx
import psycopg
import pytest

from tests.support import grants_server
from tests.support.connections import UnclosableConnection, open_without_lock, does_not_open
from tests.support.event_log import captured
# `client_with` and `SQLSpy` are imported rather than copied, so the two cannot drift.
from tests.sources.test_bdns import client_with
from tests.support.catalog import tables_of
from tests.support.sql_spy import SQLSpy

from boe_agent.commands import sweep, ingest_day
from boe_agent.commands.sweep import sweep_range, range_days
from boe_agent.db import counts, shrinkages, redacted_pages
from boe_agent.db.migrations import DEFAULT_DIRECTORY, apply
from boe_agent.sources import bdns
from boe_agent.network.client import STOPPED_BY_BLOCK

# The working range crosses the end of a 31 day month, where date arithmetic done by hand breaks.
JANUARY_30 = date(2026, 1, 30)
JANUARY_31 = date(2026, 1, 31)
FEBRUARY_1 = date(2026, 2, 1)
FEBRUARY_2 = date(2026, 2, 2)
FOUR_DAYS = (JANUARY_30, JANUARY_31, FEBRUARY_1, FEBRUARY_2)


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


def records(day: date, count_rows: int, *, version: int = 0) -> list[dict]:
    """`count_rows` grants to organisations dated on `day`. The natural person filter has its own
    tests. `version` changes `importe` without changing the count, to tell a corrected figure
    from a different number of records."""
    base = day.toordinal() * 1000
    return [
        {
            "id": base + i,
            "beneficiario": f"A{base + i:08d} ORG {i}",
            "fechaConcesion": day.isoformat(),
            "importe": 100.0 + i + version,
        }
        for i in range(count_rows)
    ]


def _as_bdns_understands_it(date_value: str) -> str:
    """The ISO day BDNS understands for a dd/mm/yyyy `date_value`, rollover included. Measured on
    2026-09-12: 32/13/2025 answers 200 with 7 records of 2026-02-01. The fake reproduces it, so
    that asking for another day than intended shows up."""
    fragments = date_value.split("/")
    day, month, year = (int(p) for p in fragments)
    year += (month - 1) // 12
    month = (month - 1) % 12 + 1
    return (date(year, month, 1) + timedelta(days=day - 1)).isoformat()


class RecordedRequest(NamedTuple):
    """A request that reached the fake: `date_value` as it travelled and `day_window` as the source
    understood it. The failure that matters is the two drifting apart."""

    date_value: str
    day_window: str
    page: int
    page_size: int


class FakeSource:
    """A fake BDNS serving several days at once. It picks the records by the date that travelled in
    the request, rolls impossible dates over as BDNS does and keeps every request."""

    def __init__(self, days: dict[str, list[dict]] | None = None, *, alter=None):
        self.days = dict(days or {})
        self.alter = alter
        self.requests: list[RecordedRequest] = []

    def put(self, day: date, day_records: list[dict]) -> None:
        self.days[day.isoformat()] = day_records

    @property
    def probes(self) -> list[str]:
        """The windows probed, in order. The probe is the request with `pageSize=1`."""
        return [p.day_window for p in self.requests if p.page_size == 1]

    @property
    def walked(self) -> list[str]:
        """The windows from which some data page was requested."""
        return [p.day_window for p in self.requests if p.page_size != 1]

    @property
    def requested_dates(self) -> list[str]:
        return [p.date_value for p in self.requests]

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        since, until = params.get("fechaDesde"), params.get("fechaHasta")
        assert since == until, (
            f"the sweep asks for one day windows: fechaDesde={since!r} "
            f"fechaHasta={until!r}"
        )
        try:
            day_window = _as_bdns_understands_it(since)
        except (ValueError, TypeError):
            # Measured: the ISO format answers HTTP 400. Swapping day and month does not fail.
            return httpx.Response(400, content=b'{"error":"invalid date"}')

        recorded_request = RecordedRequest(
            date_value=since,
            day_window=day_window,
            page=int(params.get("page", 0)),
            page_size=int(params.get("pageSize", 20)),
        )
        self.requests.append(recorded_request)

        body = grants_server.envelope(
            self.days.get(day_window, []),
            page=recorded_request.page,
            page_size=recorded_request.page_size,
        )
        if self.alter is not None:
            body = self.alter(recorded_request, body)
            if isinstance(body, httpx.Response):
                return body
        return httpx.Response(
            200,
            content=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )


def source_with(days, count_rows=5) -> FakeSource:
    """A fake source with `count_rows` records on each of `days`."""
    return FakeSource({d.isoformat(): records(d, count_rows) for d in days})


_L0_COLUMNS = (
    "id",
    "day_window",
    "page_size",
    "page",
    "total_elements",
    "fetched_at",
    "content_hash",
    "records",
    "discarded_records",
)


def l0_rows(conn) -> list[dict]:
    """The rows of L0. It closes its read transaction, because `sweep_range` refuses a connection
    with one in progress."""
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT {', '.join(_L0_COLUMNS)} FROM l0_pages "
            f"ORDER BY day_window, page, fetched_at, id"
        )
        columns = [d.name for d in cur.description]
        rows = [dict(zip(columns, row, strict=True)) for row in cur.fetchall()]
    conn.rollback()
    return rows


def observations(conn) -> list[dict]:
    """The rows of the ledger. Closes its transaction like `l0_rows`."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT day_window, total_elements, error, error_action, action "
            "FROM daily_counts ORDER BY id"
        )
        columns = [d.name for d in cur.description]
        rows = [dict(zip(columns, row, strict=True)) for row in cur.fetchall()]
    conn.rollback()
    return rows


def ingest(conn, source: FakeSource, days, *, page_size=2) -> None:
    """Leaves `days` in L0 as an ingestion would, without the sweep."""
    with client_with(source.handler) as client:
        for day in days:
            ingest_day.ingest_day(conn, client, day, page_size=page_size)


class FakeConnection:
    """All `sweep_range` looks at before touching anything: autocommit and the transaction status."""

    def __init__(self, *, autocommit=False, state=psycopg.pq.TransactionStatus.IDLE):
        self.autocommit = autocommit
        self.info = SimpleNamespace(transaction_status=state)


def _cut_probe(day_window: str):
    """An `alter` for `FakeSource` that drops the network on the probe of `day_window`."""

    def alter(recorded_request, body):
        if recorded_request.day_window == day_window and recorded_request.page_size == 1:
            raise httpx.ConnectError("the network dropped")
        return body

    return alter


def _bug_on_february_1(recorded_request, body):
    """An `alter` that raises what is not an `IngestError`: a bug of ours."""
    if recorded_request.day_window == "2026-02-01":
        raise RuntimeError("a bug, not an anomaly of the source")
    return body


class TestPreconditions:
    def test_an_autocommit_connection_is_refused(self):
        """The sweep commits once a day, and with autocommit there is no transaction to control."""
        with pytest.raises(ValueError, match="autocommit"):
            sweep_range(FakeConnection(autocommit=True), None, since=JANUARY_30,
                        until=FEBRUARY_2)

    def test_an_inverted_range_is_refused_before_touching_anything(self):
        with pytest.raises(ValueError):
            sweep_range(FakeConnection(), None, since=FEBRUARY_2, until=JANUARY_30)

    def test_a_transaction_in_progress_is_refused(self):
        """The sweep owns the transaction: it commits and rolls back per day, which would silently
        commit or discard work someone else left half done."""
        with pytest.raises(ValueError, match="transaction in progress"):
            sweep_range(
                FakeConnection(state=psycopg.pq.TransactionStatus.INTRANS),
                None,
                since=JANUARY_30,
                until=FEBRUARY_2,
            )


@pytest.mark.db
class TestUnchangedWindow:
    """A sweep over a window already ingested inserts nothing in `l0_pages` and reports every day
    unchanged."""

    def test_it_neither_writes_to_l0_nor_requests_any_page(self, conn, monkeypatch):
        source = source_with(FOUR_DAYS)
        ingest(conn, source, FOUR_DAYS)
        before = l0_rows(conn)
        assert before, "the baseline needs rows that could change"

        # A new source, so the requests counted are only the sweep's.
        from_the_sweep = source_with(FOUR_DAYS)
        spy = SQLSpy(monkeypatch)
        with client_with(from_the_sweep.handler) as client:
            sweep_range(conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=2)

        # 1. No write in L0: neither an INSERT issued...
        assert [s for s in spy.of_type("INSERT") if redacted_pages.TABLE_NAME in s] == []
        # ...nor resulting rows, `fetched_at` included.
        assert l0_rows(conn) == before
        # 2. One probe per day and not one data page.
        assert from_the_sweep.probes == [d.isoformat() for d in FOUR_DAYS]
        assert from_the_sweep.walked == []

    def test_it_records_that_each_day_was_checked(self, conn):
        """An unchanged day writes nothing in L0, so without this row "verified today" and "never
        looked at" would be the same."""
        source = source_with(FOUR_DAYS)
        ingest(conn, source, FOUR_DAYS)

        with client_with(source_with(FOUR_DAYS).handler) as client:
            sweep_range(conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=2)

        assert observations(conn) == [
            {
                "day_window": day.isoformat(),
                "total_elements": 5,
                "error": None,
                "error_action": None,
                "action": counts.ACTION_UNCHANGED,
            }
            for day in FOUR_DAYS
        ]

    def test_the_dates_printed_are_the_range_ones_and_no_others(self, conn):
        """Checks both what travelled in the request and what the source understood."""
        from_the_sweep = source_with(FOUR_DAYS)
        with client_with(from_the_sweep.handler) as client:
            sweep_range(conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=2)

        assert from_the_sweep.probes == [
            "2026-01-30",
            "2026-01-31",
            "2026-02-01",
            "2026-02-02",
        ]
        assert [p.date_value for p in from_the_sweep.requests if p.page_size == 1] == [
            "30/01/2026",
            "31/01/2026",
            "01/02/2026",
            "02/02/2026",
        ]


@pytest.mark.db
class TestNewDay:
    """A day never seen is ingested, and the ledger tells it from an unchanged one."""

    def test_a_never_seen_day_is_ingested_whole(self, conn):
        source = source_with([JANUARY_30], count_rows=5)
        assert l0_rows(conn) == []

        with client_with(source.handler) as client:
            sweep_range(conn, client, since=JANUARY_30, until=JANUARY_30, page_size=2)

        rows = l0_rows(conn)
        assert [f["day_window"] for f in rows] == ["2026-01-30"] * 3
        assert sum(f["records"] for f in rows) == 5
        assert redacted_pages.coverage(conn, day_window="2026-01-30")["total_elements"] == 5

    def test_the_ledger_tells_ingested_from_unchanged(self, conn):
        with client_with(source_with([JANUARY_30]).handler) as client:
            sweep_range(conn, client, since=JANUARY_30, until=JANUARY_30, page_size=2)
        with client_with(source_with([JANUARY_30]).handler) as client:
            sweep_range(conn, client, since=JANUARY_30, until=JANUARY_30, page_size=2)

        assert [o["action"] for o in observations(conn)] == [
            counts.ACTION_INGESTED,
            counts.ACTION_UNCHANGED,
        ]


@pytest.mark.db
class TestDetectedChange:
    """One day that stops matching triggers one repagination, of that day."""

    def test_only_the_day_that_changed_is_repaginated(self, conn):
        """The measured case: a day gains records after ingestion (+13.9% in 24 hours for 2026-09-03).
        Days here are a single page, as production pages a normal day."""
        ingest(conn, source_with(FOUR_DAYS), FOUR_DAYS, page_size=10)
        before = {f["id"]: f for f in l0_rows(conn)}

        from_the_sweep = source_with(FOUR_DAYS)
        from_the_sweep.put(FEBRUARY_1, records(FEBRUARY_1, 7))
        with client_with(from_the_sweep.handler) as client:
            sweep_range(conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=10)

        # Pages of a single day were asked, the one that changed.
        assert set(from_the_sweep.walked) == {"2026-02-01"}
        assert from_the_sweep.probes == [d.isoformat() for d in FOUR_DAYS]
        # The other days' rows are as they were, and the new ones are all of the changed day.
        after = l0_rows(conn)
        new = [f for f in after if f["id"] not in before]
        assert {f["day_window"] for f in new} == {"2026-02-01"}
        assert [f for f in after if f["id"] in before] == list(before.values())
        # The day matches again, checked against L0.
        assert redacted_pages.coverage(conn, day_window="2026-02-01")["total_elements"] == 7

        ledger = {o["day_window"]: o for o in observations(conn)}
        assert ledger["2026-02-01"]["action"] == counts.ACTION_REPAGINATED
        # The count noted is that of the pages fetched.
        assert ledger["2026-02-01"]["total_elements"] == 7
        assert [
            ledger[d.isoformat()]["action"] for d in FOUR_DAYS if d != FEBRUARY_1
        ] == [counts.ACTION_UNCHANGED] * 3

    def test_a_corrupted_total_in_l0_triggers_a_single_repagination(self, conn):
        """What is stored is corrupted, not what the source says. This is what makes it falsifiable that
        the baseline is `redacted_pages.coverage()`: a count copied in the ledger would agree with
        itself. The first sweep leaves a good count of each day, so that such a shortcut would fail
        here. One pass heals the day."""
        ingest(conn, source_with(FOUR_DAYS), FOUR_DAYS, page_size=10)
        with client_with(source_with(FOUR_DAYS).handler) as client:
            sweep_range(conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=10)

        with conn.cursor() as cur:
            cur.execute(
                "UPDATE l0_pages SET total_elements = total_elements + 1 "
                "WHERE day_window = %s",
                ("2026-01-31",),
            )
        conn.commit()

        from_the_sweep = source_with(FOUR_DAYS)
        with client_with(from_the_sweep.handler) as client:
            summary = sweep_range(
                conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=10
            )

        # One day paged again, once: a single page request in the whole sweep.
        assert from_the_sweep.walked == ["2026-01-31"]
        ledger = {o["day_window"]: o for o in observations(conn)}
        assert ledger["2026-01-31"]["action"] == counts.ACTION_REPAGINATED
        # The probe gave a number and the pages confirmed it.
        assert ledger["2026-01-31"]["total_elements"] == 5
        assert ledger["2026-01-31"]["error"] is None
        assert ledger["2026-01-31"]["error_action"] is None
        assert [
            ledger[d.isoformat()]["action"] for d in FOUR_DAYS if d != JANUARY_31
        ] == [counts.ACTION_UNCHANGED] * 3
        assert summary["failures"] == 0
        assert summary["repaginated"] == 1
        # The healing is checked against L0, with the total the source declares.
        assert redacted_pages.coverage(conn, day_window="2026-01-31")["total_elements"] == 5

    def test_a_multipage_day_that_grows_matches_again(self, conn):
        """`save_page` must compare `total_elements`: otherwise pages whose content did not change keep
        the old total and the day never matches, however often it is paged. From 5 records at
        pageSize=2 (3 pages) to 7 (4 pages)."""
        ingest(conn, source_with(FOUR_DAYS), FOUR_DAYS, page_size=2)

        from_the_sweep = source_with(FOUR_DAYS)
        from_the_sweep.put(FEBRUARY_1, records(FEBRUARY_1, 7))
        with client_with(from_the_sweep.handler) as client:
            summary = sweep_range(
                conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=2
            )

        assert set(from_the_sweep.walked) == {"2026-02-01"}
        # A single pass over the day: 4 pages (0 to 3).
        assert len(from_the_sweep.walked) == 4
        ledger = {o["day_window"]: o for o in observations(conn)}
        assert ledger["2026-02-01"]["action"] == counts.ACTION_REPAGINATED
        assert ledger["2026-02-01"]["total_elements"] == 7
        assert ledger["2026-02-01"]["error_action"] is None
        assert summary["failures"] == 0
        assert summary["windows_with_failure"] == []
        assert redacted_pages.coverage(conn, day_window="2026-02-01") == {
            "pages": 4,
            "page_size": 2,
            "total_elements": 7,
            "records": 7,
            "discarded": 0,
            "received": 7,
        }

    def test_a_multipage_day_that_loses_a_page_is_repaginated_and_matches(
        self, conn
    ):
        """From 5 records at pageSize=2 (3 pages) to 3 (2 pages). Page 2 is no longer asked and its last
        observation stays in L0 declaring 5, past the end the newer one declares, so it is not read."""
        ingest(conn, source_with(FOUR_DAYS), FOUR_DAYS, page_size=2)

        from_the_sweep = source_with(FOUR_DAYS)
        from_the_sweep.put(FEBRUARY_1, records(FEBRUARY_1, 3))
        with client_with(from_the_sweep.handler) as client:
            summary = sweep_range(
                conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=2
            )

        assert set(from_the_sweep.walked) == {"2026-02-01"}
        # A single pass over the day: 2 pages (0 and 1).
        assert len(from_the_sweep.walked) == 2
        ledger = {o["day_window"]: o for o in observations(conn)}
        assert ledger["2026-02-01"]["action"] == counts.ACTION_REPAGINATED
        assert ledger["2026-02-01"]["total_elements"] == 3
        assert ledger["2026-02-01"]["error_action"] is None
        assert summary["failures"] == 0
        assert summary["windows_with_failure"] == []
        assert redacted_pages.coverage(conn, day_window="2026-02-01") == {
            "pages": 2,
            "page_size": 2,
            "total_elements": 3,
            "records": 3,
            "discarded": 0,
            "received": 3,
        }


@pytest.mark.db
class TestFailingProbe:
    """A probe that fails never becomes a count."""

    def test_a_transport_failure_does_not_become_a_count(self, conn):
        ingest(conn, source_with(FOUR_DAYS), FOUR_DAYS, page_size=10)
        before = l0_rows(conn)

        from_the_sweep = source_with(FOUR_DAYS)
        from_the_sweep.alter = _cut_probe("2026-01-31")
        with client_with(from_the_sweep.handler) as client:
            summary = sweep_range(
                conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=10
            )

        ledger = {o["day_window"]: o for o in observations(conn)}
        # 1. No count for that day, an error.
        assert ledger["2026-01-31"]["total_elements"] is None
        assert "ConnectError" in ledger["2026-01-31"]["error"]
        assert ledger["2026-01-31"]["error_action"] is None
        assert ledger["2026-01-31"]["action"] == counts.ACTION_FAILED
        # 2. Not one page of that day was asked.
        assert "2026-01-31" not in from_the_sweep.walked
        assert l0_rows(conn) == before
        # 3. The other days were swept, the later ones included.
        assert [
            ledger[d.isoformat()]["action"] for d in FOUR_DAYS if d != JANUARY_31
        ] == [counts.ACTION_UNCHANGED] * 3
        # 4. And the summary says so.
        assert summary["failures"] == 1
        assert summary["windows_with_failure"] == ["2026-01-31"]

    def test_a_probe_declaring_zero_on_a_never_seen_day_is_empty(self, conn):
        """A 0 is never stored as a count and an empty day cannot be represented in L0, so this row is
        the only record that the day was looked at. It is not a failure: a Sunday without grants
        must not leave a cron red for ever."""
        empty_source = FakeSource({})
        assert l0_rows(conn) == [], "the premise is that L0 does not hold the day"

        with client_with(empty_source.handler) as client:
            summary = sweep_range(conn, client, since=JANUARY_30, until=JANUARY_30)

        assert empty_source.walked == []
        assert l0_rows(conn) == []
        (observation,) = observations(conn)
        assert observation["total_elements"] is None
        assert observation["error_action"] is None
        assert observation["action"] == counts.ACTION_EMPTY
        assert summary["empty"] == 1
        assert summary["failures"] == 0

    def test_a_day_l0_holds_that_the_source_now_declares_empty_is_a_failure(
        self, conn
    ):
        """A 0 for a day L0 holds is a contradiction, a shrunk day or one of the ways BDNS answers
        wrong, and both need a person. Recording it as empty would exit 0 and mark the day verified.
        Nothing is paged again and nothing is deleted from L0."""
        ingest(conn, source_with([JANUARY_30]), [JANUARY_30], page_size=10)
        before = l0_rows(conn)
        assert before, "the premise is that L0 DOES hold the day"

        empty_source = FakeSource({})
        with client_with(empty_source.handler) as client:
            summary = sweep_range(conn, client, since=JANUARY_30, until=JANUARY_30)

        (observation,) = observations(conn)
        assert observation["action"] == counts.ACTION_FAILED
        assert observation["total_elements"] is None
        assert "0 records" in observation["error"]
        assert summary["failures"] == 1
        assert summary["empty"] == 0
        assert summary["windows_with_failure"] == ["2026-01-30"]
        # Neither paged again nor touched in L0.
        assert empty_source.walked == []
        assert l0_rows(conn) == before
        # The day does not count as verified, so the periodic re-sweep looks again. The cut is an hour
        # in the past: a verifying observation would leave the list empty.
        an_hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
        assert counts.windows_unverified_since(
            conn, before_of=an_hour_ago
        ) == ["2026-01-30"]

    def _sweep_a_zero_over_a_day_l0_already_has(self, conn) -> tuple[dict, dict]:
        """The probe declares 0 on a day L0 holds. Returns the summary and the ledger row."""
        empty_source = FakeSource({})
        with client_with(empty_source.handler) as client:
            summary = sweep_range(conn, client, since=JANUARY_30, until=JANUARY_30)
        (observation,) = observations(conn)
        return summary, observation

    def _accept(self, conn, total_elements: int = 0) -> None:
        shrinkages.accept_shrinkage(
            conn, day_window=JANUARY_30.isoformat(), total_elements=total_elements,
            reason="the web shows it empty",
        )
        conn.commit()

    def test_a_zero_with_a_zero_acceptance_newer_than_l0_is_empty(self, conn):
        """A person looked at the source and accepted the empty day after the last page in L0, so the 0
        contradicts nobody."""
        ingest(conn, source_with([JANUARY_30]), [JANUARY_30], page_size=10)
        self._accept(conn)
        before = l0_rows(conn)

        summary, observation = self._sweep_a_zero_over_a_day_l0_already_has(conn)

        assert observation["action"] == counts.ACTION_EMPTY
        assert observation["total_elements"] is None
        assert summary["empty"] == 1
        assert summary["failures"] == 0
        assert l0_rows(conn) == before

    def test_a_zero_with_an_acceptance_older_than_l0_is_still_a_failure(self, conn):
        """The decision does not cover what it did not see."""
        self._accept(conn)
        ingest(conn, source_with([JANUARY_30]), [JANUARY_30], page_size=10)

        summary, observation = self._sweep_a_zero_over_a_day_l0_already_has(conn)

        assert observation["action"] == counts.ACTION_FAILED
        assert summary["failures"] == 1

    def test_a_zero_after_a_complete_observation_with_records_is_a_failure_again(
        self, conn
    ):
        """The source recovered with the same records after the acceptance, so the acceptance lapsed and
        a new 0 contradicts L0 again."""
        ingest(conn, source_with([JANUARY_30]), [JANUARY_30], page_size=10)
        self._accept(conn)
        counts.record_observation(
            conn,
            day_window=JANUARY_30.isoformat(),
            action=counts.ACTION_UNCHANGED,
            total_elements=5,
            observed_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        conn.commit()

        empty_source = FakeSource({})
        with client_with(empty_source.handler) as client:
            summary = sweep_range(conn, client, since=JANUARY_30, until=JANUARY_30)

        assert summary["failures"] == 1
        assert summary["empty"] == 0

    def test_a_zero_with_an_acceptance_of_another_total_is_still_a_failure(self, conn):
        """Only an acceptance of 0 says the day is empty."""
        ingest(conn, source_with([JANUARY_30]), [JANUARY_30], page_size=10)
        self._accept(conn, 5)

        summary, observation = self._sweep_a_zero_over_a_day_l0_already_has(conn)

        assert observation["action"] == counts.ACTION_FAILED
        assert summary["failures"] == 1

    def test_a_negative_count_is_not_a_count_either(self, conn):
        """`_read_envelope` checks that `totalElements` is an integer, not that it makes sense."""

        def alter(recorded_request, body):
            if recorded_request.page_size == 1:
                return {**body, "totalElements": -1}
            return body

        source = FakeSource({JANUARY_30.isoformat(): records(JANUARY_30, 5)},
                            alter=alter)
        with client_with(source.handler) as client:
            summary = sweep_range(conn, client, since=JANUARY_30, until=JANUARY_30)

        assert source.walked == []
        assert l0_rows(conn) == []
        (observation,) = observations(conn)
        assert observation["total_elements"] is None
        assert observation["error"] is not None
        assert observation["action"] == counts.ACTION_FAILED
        assert summary["failures"] == 1
        # Not the same thing as an empty day.
        assert summary["empty"] == 0

    def test_a_day_that_leaves_the_transaction_aborted_does_not_sink_the_sweep(
        self, conn, monkeypatch
    ):
        """The reason for the `rollback` before noting a failure. A database error half way through a
        day leaves the transaction aborted, and without it noting the failure would fail too and
        bring down the whole sweep."""
        original = redacted_pages.coverage

        def aborting_coverage(conn_, *, day_window, **kwargs):
            if day_window == "2026-01-31":
                try:
                    with conn_.cursor() as cur:
                        cur.execute("SELECT 1 / 0")
                except psycopg.errors.DivisionByZero as exc:
                    raise redacted_pages.IrreconcilableCoverage(
                        "the coverage query could not finish"
                    ) from exc
            return original(conn_, day_window=day_window, **kwargs)

        monkeypatch.setattr(redacted_pages, "coverage", aborting_coverage)

        source = source_with(FOUR_DAYS)
        with client_with(source.handler) as client:
            summary = sweep_range(
                conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=10
            )

        ledger = {o["day_window"]: o for o in observations(conn)}
        assert ledger["2026-01-31"]["action"] == counts.ACTION_FAILED
        assert ledger["2026-01-31"]["total_elements"] == 5
        assert ledger["2026-01-31"]["error_action"] is not None
        # All four days were swept.
        assert summary["days"] == 4
        assert summary["failures"] == 1
        assert ledger["2026-02-02"]["action"] == counts.ACTION_INGESTED

    def test_a_mid_walk_waf_block_stops_the_sweep_after_noting_the_day(
        self, conn
    ):
        """The block arrives while day 2 of 3 is paged again: page 0 stays, the day is noted as failed
        and day 3 is not asked. Otherwise every remaining day would be noted as a stopped client."""

        def alter(recorded_request, body):
            if recorded_request.day_window == "2026-01-31" and recorded_request.page != 0:
                return httpx.Response(200, content=b"<html>Rejected</html>")
            return body

        three_days = (JANUARY_30, JANUARY_31, FEBRUARY_1)
        from_the_sweep = FakeSource(
            {d.isoformat(): records(d, 5) for d in three_days}, alter=alter
        )
        with client_with(from_the_sweep.handler) as client:
            summary = sweep_range(
                conn, client, since=JANUARY_30, until=FEBRUARY_1, page_size=2
            )
            assert client.stop is not None
            assert client.stop.reason == STOPPED_BY_BLOCK

        ledger = observations(conn)
        assert [o["day_window"] for o in ledger] == ["2026-01-30", "2026-01-31"]
        assert ledger[1]["action"] == counts.ACTION_FAILED
        assert ledger[1]["total_elements"] == 5
        assert "WAF" in ledger[1]["error_action"]
        # Page 0 of the broken day was committed before the block.
        assert [f["page"] for f in l0_rows(conn) if f["day_window"] == "2026-01-31"] == [0]
        assert "2026-02-01" not in from_the_sweep.probes
        assert (
            "the sweep covered 2 days of the 3 in the requested range"
            in sweep.exit_reasons(summary)
        )


def shift_page_1(day_window: str):
    """An `alter` for `FakeSource`: page 1 of `day_window` starts with the last record of page 0, as
    if a record had been added above and another removed below, with the total unchanged."""

    def alter(recorded_request, body):
        if recorded_request.day_window == day_window and recorded_request.page == 1:
            everything = records(date.fromisoformat(day_window), 5)
            since = recorded_request.page * recorded_request.page_size - 1
            body = {**body, "content": everything[since : since + recorded_request.page_size]}
        return body

    return alter


@pytest.mark.db
class TestDayThatShiftsMidPass:
    """A day with a record twice must be noted as failed, never as unchanged or ingested."""

    def test_the_day_is_noted_as_failed_and_the_repeated_page_is_not_written(self, conn):
        source = source_with(FOUR_DAYS)
        source.alter = shift_page_1(JANUARY_31.isoformat())

        with client_with(source.handler) as client:
            summary = sweep_range(
                conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=2
            )

        ledger = {o["day_window"]: o for o in observations(conn)}
        assert ledger["2026-01-31"]["action"] == counts.ACTION_FAILED
        assert ledger["2026-01-31"]["total_elements"] == 5
        assert "same record" in ledger["2026-01-31"]["error_action"]
        # The other three days were fetched whole.
        assert [
            ledger[d.isoformat()]["action"] for d in FOUR_DAYS if d != JANUARY_31
        ] == [counts.ACTION_INGESTED] * 3
        assert summary["failures"] == 1
        assert summary["windows_with_failure"] == ["2026-01-31"]
        # Only page 0 of the broken day reached L0.
        assert [f["page"] for f in l0_rows(conn) if f["day_window"] == "2026-01-31"] == [0]

    def test_while_the_shift_lasts_the_day_fails_again(self, conn):
        """L0 cannot declare coverage, so a second sweep pages again and fails again."""
        source = source_with((JANUARY_31,))
        source.alter = shift_page_1(JANUARY_31.isoformat())

        with client_with(source.handler) as client:
            sweep_range(conn, client, since=JANUARY_31, until=JANUARY_31, page_size=2)
            summary = sweep_range(conn, client, since=JANUARY_31, until=JANUARY_31, page_size=2)

        assert [o["action"] for o in observations(conn)] == [counts.ACTION_FAILED] * 2
        assert summary["failures"] == 1 and summary["unchanged"] == 0


@pytest.mark.db
class TestProgress:
    def test_it_reports_each_day_as_it_is_committed_not_at_the_end(self, conn):
        """A report emitted only on return is lost with the exception. The failure raised here is a bug
        and not an `IngestError`: what was reported is already committed, and the bug is not
        swallowed as a bad day."""
        completed: list = []

        from_the_sweep = source_with(FOUR_DAYS)
        from_the_sweep.alter = _bug_on_february_1
        with client_with(from_the_sweep.handler) as client:
            with pytest.raises(RuntimeError):
                sweep_range(
                    conn,
                    client,
                    since=JANUARY_30,
                    until=FEBRUARY_2,
                    page_size=10,
                    on_complete=completed.append,
                )

        assert [r.day_window for r in completed] == ["2026-01-30", "2026-01-31"]
        assert [r.action for r in completed] == [counts.ACTION_INGESTED] * 2
        # What was reported is committed, not pending in a transaction the exception took away.
        conn.rollback()
        assert [o["day_window"] for o in observations(conn)] == [
            "2026-01-30",
            "2026-01-31",
        ]


@pytest.mark.db
class TestCLI:

    def test_it_exits_nonzero_when_any_day_fails(
        self, conn, monkeypatch, capsys
    ):
        """Nobody reads the output of a cron job that says it went well."""

        source = source_with(FOUR_DAYS)
        source.alter = _cut_probe("2026-01-31")
        _prepare_cli(monkeypatch, conn, source, "2026-01-30", "2026-02-02")

        with pytest.raises(SystemExit) as excinfo:
            sweep._main()

        assert excinfo.value.code != 0
        # The failed day is named: an exit code alone says nothing to fix.
        assert "2026-01-31" in capsys.readouterr().out

    def test_without_both_arguments_it_sweeps_nothing(self, monkeypatch):
        monkeypatch.setattr("sys.argv", ["sweep", "2026-01-30"])
        with pytest.raises(SystemExit):
            sweep._main()


def _prepare_cli(
    monkeypatch, conn, source: FakeSource, since: str, until: str,
    *, completeness: bool = False,
):
    """Replaces what the CLI fetches by itself: connection, HTTP client and arguments. The sweeping
    mode opens with `open_for_writing` and `--completeness` with `connect_db`; the other way raises."""
    client = sweep.Client(
        transport=httpx.MockTransport(source.handler), retries=1
    )
    if completeness:
        monkeypatch.setattr(sweep, "open_for_writing", does_not_open("--completeness opens with connect_db"))
        monkeypatch.setattr(sweep, "connect_db", lambda: UnclosableConnection(conn))
    else:
        monkeypatch.setattr(sweep, "open_for_writing", open_without_lock(conn))
        monkeypatch.setattr(
            sweep, "connect_db", does_not_open("the sweeping mode opens with open_for_writing, not connect_db")
        )
    monkeypatch.setattr(sweep, "Client", lambda *a, **k: client)
    flags = ["--completeness"] if completeness else []
    monkeypatch.setattr("sys.argv", ["sweep", *flags, since, until])


# The `action -> counter` mapping, written by hand: built from `sweep._COUNTER`, swapped
# counters would change the code and the expectation at once.
_EXPECTED_COUNTER = {
    "ingested": "ingested",
    "repaginated": "repaginated",
    "unchanged": "unchanged",
    "empty": "empty",
    "failure": "failures",
}


class TestSummaryCounters:
    """The summary a person reads can lie while the ledger is perfect."""

    def test_every_ledger_action_has_its_counter(self):
        """A new action without a counter would raise `KeyError` half way through a long sweep."""
        assert set(sweep._COUNTER) == set(counts.ACTIONS)
        assert sweep._COUNTER == _EXPECTED_COUNTER


@pytest.mark.db
class TestSummaryAgainstLedger:
    def test_the_five_counters_match_what_was_left_in_the_ledger(
        self, conn, monkeypatch
    ):
        """The five actions at once over fifteen days, against the rows written. Each action gets a
        different number of days, so that any swap in `_COUNTER` moves a figure:

        unchanged 1 (in L0), repaginated 2 (in L0, source grew), ingested 3 (never seen),
        empty 4 (never seen, source empty), failure 5 (probe cut)."""
        breakdown = {
            "unchanged": 1,
            "repaginated": 2,
            "ingested": 3,
            "empty": 4,
            "failure": 5,
        }
        days = range_days(date(2026, 1, 24), date(2026, 2, 7))
        action_of = dict(
            zip(
                days,
                [action for action, n in breakdown.items() for _ in range(n)],
                strict=True,
            )
        )
        in_l0 = [d for d, a in action_of.items() if a in ("unchanged", "repaginated")]
        ingest(conn, source_with(in_l0), in_l0, page_size=10)

        def alter(recorded_request, body):
            if action_of.get(date.fromisoformat(recorded_request.day_window)) == "failure":
                raise httpx.ConnectError("the network dropped")
            return body

        source = FakeSource(
            {
                d.isoformat(): records(d, 7 if a == "repaginated" else 5)
                for d, a in action_of.items()
                if a in ("unchanged", "repaginated", "ingested")
            },
            alter=alter,
        )
        with client_with(source.handler) as client:
            summary = sweep_range(
                conn, client, since=days[0], until=days[-1], page_size=10
            )

        # What happened, read from the ledger through this file's mapping.
        expected = dict.fromkeys(_EXPECTED_COUNTER.values(), 0)
        for observation in observations(conn):
            expected[_EXPECTED_COUNTER[observation["action"]]] += 1

        assert expected == {
            "unchanged": 1,
            "repaginated": 2,
            "ingested": 3,
            "empty": 4,
            "failures": 5,
        }, "the setup must give the five actions, each with its own count"
        assert {key: summary[key] for key in expected} == expected
        assert summary["days"] == 15
        assert sum(expected.values()) == summary["days"]


@pytest.mark.db
class TestBugsAreNotSwallowed:
    """`_DAY_FAILURES` means the source answered something odd. Some `IngestError`s describe a bug
    of ours, and swallowing them would retry a broken program day after day against a public API
    behind a WAF."""

    def test_a_broken_natural_persons_filter_stops_the_sweep(
        self, conn, monkeypatch
    ):
        """`NaturalPersonInL0` guards the binding rule that no natural person from BDNS is stored. It is
        simulated by disconnecting the filter, without touching the guard."""
        monkeypatch.setattr(
            bdns, "filter_natural_persons", lambda records_: (records_, 0)
        )
        with_person = records(JANUARY_30, 4)
        with_person[2] = {**with_person[2], "beneficiario": "****1234* NAME"}
        source = FakeSource(
            {
                JANUARY_30.isoformat(): with_person,
                JANUARY_31.isoformat(): records(JANUARY_31, 5),
            }
        )

        with client_with(source.handler) as client:
            with pytest.raises(redacted_pages.NaturalPersonInL0):
                sweep_range(conn, client, since=JANUARY_30, until=JANUARY_31, page_size=10)

        # The sweep stops at the broken day: no failure row, and the next day is not probed.
        assert observations(conn) == []
        assert source.probes == ["2026-01-30"]

    def test_a_broken_hash_stops_the_sweep(self, conn, monkeypatch):
        """`AlteredContent` says that what Postgres returns are not the bytes hashed. Simulated with a
        broken hash function of our own."""
        counter = iter(range(1000))
        original = redacted_pages.canonical_hash
        monkeypatch.setattr(
            redacted_pages,
            "canonical_hash",
            lambda canonical: original(f"{canonical}{next(counter)}"),
        )
        source = source_with([JANUARY_30, JANUARY_31])

        with client_with(source.handler) as client:
            with pytest.raises(redacted_pages.AlteredContent):
                sweep_range(conn, client, since=JANUARY_30, until=JANUARY_31, page_size=10)

        assert observations(conn) == []
        assert source.probes == ["2026-01-30"]


@pytest.mark.db
class TestCLIPerDayReport:
    """The per day report of the only real caller, checked line by line."""

    def test_it_prints_one_line_per_day_besides_the_summary(
        self, conn, monkeypatch, capsys
    ):
        _prepare_cli(monkeypatch, conn, source_with(FOUR_DAYS), "2026-01-30",
                     "2026-02-02")

        sweep._main()  # no SystemExit: a clean sweep exits 0

        lines = capsys.readouterr().out.splitlines()
        # The first four lines, in order and before the summary.
        assert lines[:4] == [
            "2026-01-30: ingested (5 records)",
            "2026-01-31: ingested (5 records)",
            "2026-02-01: ingested (5 records)",
            "2026-02-02: ingested (5 records)",
        ]
        assert lines[4].startswith("{"), "the summary comes after, not instead"

    def test_the_days_already_done_are_printed_when_the_sweep_blows_up(
        self, conn, monkeypatch, capsys
    ):
        """If the sweep dies the summary is never printed, and the per day lines are all there is."""

        source = source_with(FOUR_DAYS)
        source.alter = _bug_on_february_1
        _prepare_cli(monkeypatch, conn, source, "2026-01-30", "2026-02-02")

        with pytest.raises(RuntimeError):
            sweep._main()

        output = capsys.readouterr().out
        assert output.splitlines() == [
            "2026-01-30: ingested (5 records)",
            "2026-01-31: ingested (5 records)",
        ]
        assert "{" not in output, "the summary was never printed, and there is still a report"


@pytest.mark.db
class TestCallersUncommittedWork:
    def test_the_callers_uncommitted_work_survives(self, conn):
        """The precondition against a real database: the sweep refuses to start and the caller's
        pending work is still there."""
        with conn.cursor() as cur:
            cur.execute("CREATE TABLE callers_work (x int)")
            cur.execute("INSERT INTO callers_work VALUES (1)")

        source = source_with([JANUARY_30])
        with client_with(source.handler) as client:
            with pytest.raises(ValueError, match="transaction in progress"):
                sweep_range(conn, client, since=JANUARY_30, until=JANUARY_30)

        with conn.cursor() as cur:
            cur.execute("SELECT x FROM callers_work")
            assert cur.fetchall() == [(1,)]
        conn.rollback()
        # Refused at the door, without a request.
        assert source.requests == []


# --------------------------------------------------------- completeness of a range

JANUARY_1 = date(2025, 1, 1)
DECEMBER_31 = date(2025, 12, 31)


def _note(conn, day_window: str, action: str, **extra) -> None:
    """Writes a ledger row without the sweep, and commits."""
    counts.record_observation(conn, day_window=day_window, action=action, **extra)
    conn.commit()


def _completeness(conn, since: date, until: date) -> dict:
    """`range_completeness` and the rollback of its read transaction."""
    result = sweep.range_completeness(conn, since=since, until=until)
    conn.rollback()
    return result


@pytest.mark.db
class TestRangeCompleteness:
    """The state of each day of `[since, until]`. The figure is anchored on the calendar asked for,
    not on the rows found: otherwise a range nobody looked at would read as complete."""

    def test_a_year_without_any_row_is_not_complete(self, conn):
        """365 days and an empty ledger: nobody looked at them."""
        result = _completeness(conn, JANUARY_1, DECEMBER_31)

        assert result["requested_days"] == 365
        assert result["never_attempted"] == 365
        assert result["covered"] == 0
        assert result["complete"] is False

    def test_a_whole_year_of_confirmed_empty_days_is_complete(self, conn):
        """The sibling of the test above: both have `covered == 0` and only this one is complete, so the
        CLI exits 0."""
        for day in range_days(JANUARY_1, DECEMBER_31):
            counts.record_observation(
                conn,
                day_window=day.isoformat(),
                action=counts.ACTION_EMPTY,
                error="the source declares 0 records",
            )
        conn.commit()

        result = _completeness(conn, JANUARY_1, DECEMBER_31)

        assert result["requested_days"] == 365
        assert result["empty"] == 365
        assert result["never_attempted"] == 0
        assert result["covered"] == 0
        assert result["complete"] is True
        assert sweep.exit_reasons(
            {
                "days": 365,
                "requested_days": 365,
                "failures": 0,
                "windows_with_failure": [],
                "completeness": result,
            }
        ) == []

    def test_the_five_branches_have_a_population_and_add_up_to_the_denominator(self, conn):
        """2025-02-01  ingested in the ledger and held by L0  -> covered
        2025-02-02  empty                                  -> empty
        2025-02-03  failure                                -> failed
        2025-02-04  no row                                 -> never attempted
        2025-02-05  unchanged in the ledger, nothing in L0 -> unbacked"""
        covered = date(2025, 2, 1)
        ingest(conn, source_with([covered]), [covered], page_size=10)
        _note(
            conn,
            covered.isoformat(),
            counts.ACTION_INGESTED,
            total_elements=5,
        )
        _note(
            conn,
            "2025-02-02",
            counts.ACTION_EMPTY,
            error="the source declares 0 records",
        )
        _note(conn, "2025-02-03", counts.ACTION_FAILED, error="the network dropped")
        # 2025-02-04 is not noted: the day never attempted.
        _note(
            conn, "2025-02-05", counts.ACTION_UNCHANGED, total_elements=5
        )

        result = _completeness(conn, covered, date(2025, 2, 5))

        assert result["requested_days"] == 5
        assert result["covered"] == 1
        assert result["empty"] == 1
        assert result["failed"] == 1
        assert result["never_attempted"] == 1
        assert result["unbacked"] == 1
        assert result["complete"] is False
        assert result["failed_windows"] == ["2025-02-03"]
        assert result["unbacked_windows"] == ["2025-02-05"]
        assert result["never_attempted_ranges"] == [("2025-02-04", "2025-02-04")]
        # A partition of the calendar.
        assert (
            result["covered"]
            + result["empty"]
            + result["failed"]
            + result["never_attempted"]
            + result["unbacked"]
        ) == result["requested_days"]

    def test_a_day_the_ledger_calls_fetched_but_l0_does_not_hold_is_not_covered(
        self, conn
    ):
        """Believing the ledger would publish coverage over a hole, so L0 is asked."""
        _note(conn, "2025-04-10", counts.ACTION_UNCHANGED, total_elements=5)

        result = _completeness(conn, date(2025, 4, 10), date(2025, 4, 10))

        assert result["covered"] == 0
        assert result["unbacked"] == 1
        assert result["complete"] is False

    def test_a_truly_ingested_day_does_count_as_covered(self, conn):
        """Positive control: a query that never answered `covered` would pass the test above."""
        day = date(2025, 4, 11)
        ingest(conn, source_with([day]), [day], page_size=10)
        _note(conn, day.isoformat(), counts.ACTION_INGESTED, total_elements=5)

        result = _completeness(conn, day, day)

        assert result["covered"] == 1
        assert result["unbacked"] == 0
        assert result["complete"] is True

    def test_it_does_not_look_at_days_outside_the_range(self, conn):
        _note(conn, "2025-10-01", counts.ACTION_FAILED, error="the network dropped")
        _note(
            conn,
            "2025-03-01",
            counts.ACTION_EMPTY,
            error="the source declares 0 records",
        )

        result = _completeness(conn, date(2025, 3, 1), date(2025, 3, 1))

        assert result["requested_days"] == 1
        assert result["failed"] == 0
        assert result["complete"] is True

    def test_never_attempted_days_are_grouped_into_contiguous_ranges(self, conn):
        """The stretches are the whole list, compressed into what an operator hands back to the sweep."""
        for day in ("2025-01-03", "2025-01-04", "2025-01-08"):
            _note(
                conn,
                day,
                counts.ACTION_EMPTY,
                error="the source declares 0 records",
            )

        result = _completeness(conn, JANUARY_1, date(2025, 1, 10))

        assert result["never_attempted_ranges"] == [
            ("2025-01-01", "2025-01-02"),
            ("2025-01-05", "2025-01-07"),
            ("2025-01-09", "2025-01-10"),
        ]
        assert result["never_attempted"] == 7

    def test_an_inverted_range_is_refused(self, conn):
        """An empty calendar would read as complete over zero days."""
        with pytest.raises(ValueError):
            sweep.range_completeness(
                conn, since=DECEMBER_31, until=JANUARY_1
            )


@pytest.mark.db
class TestSummaryDescribesTheRange:
    """The summary of `sweep_range` describes the range, not the invocation."""

    def test_the_summary_carries_the_range_and_its_denominator(self, conn):
        with client_with(source_with(FOUR_DAYS).handler) as client:
            summary = sweep_range(
                conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=10
            )

        assert summary["since"] == "2026-01-30"
        assert summary["until"] == "2026-02-02"
        assert summary["requested_days"] == 4

    def test_the_summary_carries_the_completeness_read_from_the_ledger(self, conn):
        """The failed day appears because its ledger row says so, not because the loop counted it."""

        source = source_with(FOUR_DAYS)
        source.alter = _cut_probe("2026-01-31")
        with client_with(source.handler) as client:
            summary = sweep_range(
                conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=10
            )

        completeness = summary["completeness"]
        assert completeness["requested_days"] == 4
        assert completeness["covered"] == 3
        assert completeness["failed"] == 1
        assert completeness["failed_windows"] == ["2026-01-31"]
        assert completeness["never_attempted"] == 0
        assert completeness["complete"] is False

    def test_a_clean_sweep_declares_the_range_complete(self, conn):
        """Positive control: a `complete` always false would pass the test above."""
        with client_with(source_with(FOUR_DAYS).handler) as client:
            summary = sweep_range(
                conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=10
            )

        assert summary["completeness"]["complete"] is True
        assert summary["completeness"]["covered"] == 4

    def test_sweep_returns_the_connection_with_no_transaction_in_progress(self, conn):
        """The completeness read opens a transaction, and the next `sweep_range` refuses one."""
        with client_with(source_with([JANUARY_30]).handler) as client:
            sweep_range(conn, client, since=JANUARY_30, until=JANUARY_30, page_size=10)

        assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


@pytest.mark.db
class TestEventLog:
    """The sweep logs one `sweep.day` per day and one `sweep.range` at the end. The line read is the
    one the real handler wrote."""

    def test_a_clean_sweep_leaves_one_sweep_day_event_per_day_of_the_range(self, conn):
        with captured() as events:
            with client_with(source_with(FOUR_DAYS).handler) as client:
                sweep_range(conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=10)

        days = events.named("sweep.day")
        assert [e["day_window"] for e in days] == [d.isoformat() for d in FOUR_DAYS]
        assert {e["level"] for e in days} == {"INFO"}
        assert {e["source"] for e in days} == {"bdns"}
        assert {e["action"] for e in days} == {counts.ACTION_INGESTED}
        assert all(e["seconds"] >= 0 for e in days)

        (date_range,) = events.named("sweep.range")
        assert date_range["level"] == "INFO"
        assert date_range["source"] == "bdns"
        assert date_range["requested_days"] == 4
        assert date_range["completeness"]["complete"] is True

    def test_a_failing_day_is_logged_as_warning_and_with_the_range_incomplete(self, conn):
        source = source_with(FOUR_DAYS)
        source.alter = _cut_probe("2026-01-31")
        with captured() as events:
            with client_with(source.handler) as client:
                sweep_range(conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=10)

        by_day = {e["day_window"]: e for e in events.named("sweep.day")}
        assert list(by_day) == [d.isoformat() for d in FOUR_DAYS]
        bad = by_day["2026-01-31"]
        assert bad["level"] == "WARNING"
        assert bad["action"] == counts.ACTION_FAILED
        assert "ConnectError" in bad["error"]
        assert [e["level"] for v, e in by_day.items() if v != "2026-01-31"] == ["INFO"] * 3

        (date_range,) = events.named("sweep.range")
        assert date_range["level"] == "WARNING"
        assert date_range["failures"] == 1
        assert date_range["windows_with_failure"] == ["2026-01-31"]
        assert date_range["completeness"]["complete"] is False


class TestExitReasons:
    """Why the CLI cannot exit 0, tested apart from `_main` so that every branch has input. The day
    to be named is inside the range, so a reason printing only the ends cannot name it, and each
    reason is also told apart by its sentence."""

    # Strictly inside the range of the summary below, [2026-01-30, 2026-02-02].
    INTERIOR_DAY = "2026-02-01"

    @staticmethod
    def _summary(**changes) -> dict:
        completeness: dict[str, object] = {
            "since": "2026-01-30",
            "until": "2026-02-02",
            "requested_days": 4,
            "covered": 4,
            "empty": 0,
            "failed": 0,
            "never_attempted": 0,
            "unbacked": 0,
            "failed_windows": [],
            "unbacked_windows": [],
            "never_attempted_ranges": [],
            "complete": True,
        }
        base: dict[str, object] = {
            "days": 4,
            "requested_days": 4,
            "failures": 0,
            "windows_with_failure": [],
            "completeness": completeness,
        }
        completeness.update(changes.pop("completeness", {}))
        base.update(changes)
        return base

    def test_a_clean_sweep_gives_no_reason(self):
        """Positive control: an `exit_reasons` that always returned something would pass the rest."""
        assert sweep.exit_reasons(self._summary()) == []

    def test_a_failed_day_gives_a_reason(self):
        """Two reasons: `failures` says what broke in this run and `failed` what the ledger records as
        broken. A day failing now shows up in both."""
        reasons = sweep.exit_reasons(
            self._summary(
                failures=1,
                windows_with_failure=["2026-01-31"],
                completeness={
                    "covered": 3,
                    "failed": 1,
                    "failed_windows": ["2026-01-31"],
                    "complete": False,
                },
            )
        )

        assert len(reasons) == 2, reasons
        from_the_invocation = [m for m in reasons if "days failed" in m]
        in_ledger = [m for m in reasons if "recorded as failed in the ledger" in m]
        assert len(from_the_invocation) == 1, reasons
        assert len(in_ledger) == 1, reasons
        assert "2026-01-31" in from_the_invocation[0]
        assert "2026-01-31" in in_ledger[0]

    def test_an_incomplete_range_without_any_failure_gives_a_reason(self):
        """No failure and the range half done must not exit 0."""
        reasons = sweep.exit_reasons(
            self._summary(
                days=165,
                requested_days=165,
                completeness={
                    "since": "2025-01-01",
                    "until": "2025-12-31",
                    "requested_days": 365,
                    "covered": 165,
                    "never_attempted": 200,
                    "never_attempted_ranges": [("2025-01-01", "2025-07-19")],
                    "complete": False,
                },
            )
        )

        assert reasons != []
        assert any("200" in m and "365" in m for m in reasons)

    def test_a_day_without_backing_in_l0_gives_a_reason(self):
        """The day is strictly inside the range and `len == 1`, so only the backing branch can satisfy
        both the day and `NO_BACKING_REASON`."""
        reasons = sweep.exit_reasons(
            self._summary(
                completeness={
                    "covered": 3,
                    "unbacked": 1,
                    "unbacked_windows": [self.INTERIOR_DAY],
                    "complete": False,
                }
            )
        )

        assert len(reasons) == 1, reasons
        (reason,) = reasons
        assert self.INTERIOR_DAY in reason, reason
        assert sweep.NO_BACKING_REASON in reason, reason
        # The figure with its denominator.
        assert "1 of the 4 days" in reason, reason

    def test_a_failure_inherited_from_another_pass_gives_a_reason(self):
        """An earlier pass left a day failed: the range is still not complete."""
        reasons = sweep.exit_reasons(
            self._summary(
                failures=0,
                windows_with_failure=[],
                completeness={
                    "covered": 3,
                    "failed": 1,
                    "failed_windows": ["2026-01-15"],
                    "complete": False,
                },
            )
        )

        assert len(reasons) == 1, reasons
        (reason,) = reasons
        # One: with `failures == 0` there is no reason from this invocation.
        assert "recorded as failed in the ledger" in reason, reason
        assert "2026-01-15" in reason, reason

    def test_the_closing_guard_cannot_name_an_interior_day(self):
        """`complete` false with no known branch must still give a reason. It names only the two ends of
        the range, so an interior day in any output can only come from the branch that counts it."""
        reasons = sweep.exit_reasons(
            self._summary(completeness={"complete": False})
        )

        assert len(reasons) == 1, reasons
        (reason,) = reasons
        assert self.INTERIOR_DAY not in reason, reason
        assert sweep.NO_BACKING_REASON not in reason, reason
        # All it names: the two ends.
        assert "2026-01-30" in reason and "2026-02-02" in reason, reason

    def test_walking_fewer_days_than_requested_gives_a_reason(self):
        """No caller can produce this today; if one ever does, it must not pass with a smaller
        denominator."""
        reasons = sweep.exit_reasons(
            self._summary(days=3, requested_days=4)
        )

        assert len(reasons) == 1, reasons
        assert "covered 3 days of the 4" in reasons[0], reasons


@pytest.mark.db
class TestCompletenessCLI:
    """Asking for the completeness of a range without sweeping it."""

    def test_it_sees_the_days_the_relaunched_sweep_did_not_touch(
        self, conn, monkeypatch, capsys
    ):
        """The last two days of a range of five are swept and the five are asked about."""
        swept = [date(2025, 3, 4), date(2025, 3, 5)]
        with client_with(source_with(swept).handler) as client:
            sweep_range(
                conn, client, since=swept[0], until=swept[1], page_size=10
            )

        _prepare_cli(
            monkeypatch, conn, FakeSource(), "2025-03-01", "2025-03-05", completeness=True
        )

        with pytest.raises(SystemExit) as excinfo:
            sweep._main()

        assert excinfo.value.code != 0
        output = capsys.readouterr().out
        assert "2025-03-01" in output and "2025-03-03" in output

    def test_it_exits_zero_when_the_range_is_complete(
        self, conn, monkeypatch
    ):
        """Positive control: the mode must be able to say yes."""
        with client_with(source_with(FOUR_DAYS).handler) as client:
            sweep_range(conn, client, since=JANUARY_30, until=FEBRUARY_2, page_size=10)

        _prepare_cli(
            monkeypatch, conn, FakeSource(), "2026-01-30", "2026-02-02", completeness=True
        )

        sweep._main()  # no SystemExit: the exit code is 0


def _applied_versions(conn) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT version FROM migrations ORDER BY version")
        return [row[0] for row in cur.fetchall()]


def _leave_the_last_migration_pending(conn) -> None:
    """The full schema, with the last migration missing from the record of applied ones."""
    apply(conn, DEFAULT_DIRECTORY)
    conn.execute("DELETE FROM migrations WHERE version = (SELECT max(version) FROM migrations)")
    conn.commit()


@pytest.mark.db
class TestCompletenessIsReadOnly:
    """`--completeness` writes nothing and applies no migration: applying one freezes its checksum
    for good."""

    def test_it_does_not_apply_pending_migrations(
        self, db_connection, tmp_path, monkeypatch, capsys
    ):
        """A writable database with a migration pending must stay as it was. The `READ ONLY` test below
        cannot see this: a mode that migrated and swallowed the error would pass it."""
        _leave_the_last_migration_pending(db_connection)
        before = _applied_versions(db_connection)

        _prepare_cli(
            monkeypatch, db_connection, FakeSource(), "2025-01-01", "2025-12-31", completeness=True
        )

        with pytest.raises(SystemExit):
            sweep._main()

        db_connection.rollback()
        assert _applied_versions(db_connection) == before
        # Positive control: the mode got to answer.
        output = capsys.readouterr().out
        assert any(
            "NEVER ATTEMPTED" in line and "365 of 365" in line
            for line in output.splitlines()
        ), output

    def test_it_answers_the_same_on_a_session_that_allows_no_writes(
        self, db_connection, tmp_path, monkeypatch, capsys
    ):
        """PostgreSQL itself refuses, so a write that is rolled back before the end also shows up."""
        _leave_the_last_migration_pending(db_connection)
        db_connection.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
        db_connection.commit()

        _prepare_cli(
            monkeypatch, db_connection, FakeSource(), "2025-01-01", "2025-12-31", completeness=True
        )

        code = None
        try:
            sweep._main()
        except SystemExit as output:
            code = output.code
        except Exception as exc:  # the failure is the finding
            pytest.fail(
                f"--completeness tried to write on a read only session: {exc!r}"
            )

        assert code is not None and code != 0
        printed = capsys.readouterr().out
        assert "365" in printed
        never = [line for line in printed.splitlines() if "NEVER ATTEMPTED" in line]
        assert len(never) == 1 and "365 of 365" in never[0], printed
        assert "complete: False" in printed, printed

    def test_without_the_ledger_it_says_so_and_does_not_fabricate_it(
        self, db_connection, monkeypatch
    ):
        """It says so and exits non zero; it does not create the schema to answer that there is nothing."""
        _prepare_cli(
            monkeypatch, db_connection, FakeSource(), "2025-01-01", "2025-12-31", completeness=True
        )

        with pytest.raises(SystemExit) as excinfo:
            sweep._main()

        assert excinfo.value.code != 0
        assert "daily_counts" in str(excinfo.value.code)
        db_connection.rollback()
        assert tables_of(db_connection) == set()

    def test_it_requires_l0_even_if_the_ledger_is_empty(
        self, db_connection, tmp_path, monkeypatch
    ):
        """`range_completeness` only asks L0 about fetched days, so the check must cover what the mode
        may need: otherwise it dies later, on a database with data, with a raw `UndefinedTable`."""
        apply(db_connection, DEFAULT_DIRECTORY)
        db_connection.execute("DROP TABLE l0_pages CASCADE")
        db_connection.commit()

        _prepare_cli(
            monkeypatch, db_connection, FakeSource(), "2025-01-01", "2025-12-31", completeness=True
        )

        with pytest.raises(SystemExit) as excinfo:
            sweep._main()

        assert excinfo.value.code != 0
        assert "l0_pages" in str(excinfo.value.code)
