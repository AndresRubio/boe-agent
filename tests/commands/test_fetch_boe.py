"""The BOE day: writing order, coverage and exit code.

Three facts about a day that must not be read as one another: no edition (a 404 observed on a
Sunday), an edition without section 5A, and incomplete (a declared notice is not on disk). The
first two are complete days and exit 0; the third exits 1. The scenarios in
`tests/bdd/test_fetch_boe.py` cover the Sunday, the weekday 404 and the plain complete and
incomplete days. No socket is opened: everything goes through `httpx.MockTransport`.
"""

import json
import sys
from datetime import date

import httpx
import psycopg
import pytest

from tests.support.connections import open_without_lock

from boe_agent.commands import fetch_boe
from boe_agent.db import verbatim_documents as docs
from boe_agent.sources.boe import UnexpectedDocument, UnreadableSummary
from boe_agent.network.client import Client, InvalidResponse

pytestmark = pytest.mark.db

NOTICE = '<?xml version="1.0"?><documento><metadatos/></documento>'

WEDNESDAY = date(2025, 3, 12)
SUNDAY = date(2025, 3, 9)
#: A Wednesday, measured, that publishes an edition with no 5A.
JANUARY_1ST = date(2025, 1, 1)


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


def _summary_json(ids, *, identifier="BOE-S-2025-61"):
    return json.dumps({"data": {"sumario": {
        "metadatos": {}, "diario": [{
            "numero": "61",
            "sumario_diario": {"identificador": identifier},
            "seccion": [{"codigo": "5A", "departamento": [
                {"item": [{"identificador": i, "titulo": "t"} for i in ids]}]}],
        }]}}})


def _summary_without_5a():
    """2025-01-01 as measured: sections `1`, `2A`, `2B` and `3`, a published day with no
    contracting notices."""
    return json.dumps({"data": {"sumario": {
        "metadatos": {}, "diario": [{
            "numero": "1",
            "sumario_diario": {"identificador": "BOE-S-2025-1"},
            "seccion": [
                {"codigo": "1", "departamento": [{"item": {"identificador": "BOE-A-2025-1"}}]},
                {"codigo": "2A", "departamento": [{"item": {"identificador": "BOE-A-2025-2"}}]},
                {"codigo": "2B", "departamento": [{"item": {"identificador": "BOE-A-2025-3"}}]},
                {"codigo": "3", "departamento": [{"item": {"identificador": "BOE-A-2025-4"}}]},
            ],
        }]}}})


def _summary_with_empty_5a():
    """A 5A that exists and yields no identifier: an unknown shape."""
    return json.dumps({"data": {"sumario": {
        "metadatos": {}, "diario": [{
            "numero": "61",
            "sumario_diario": {"identificador": "BOE-S-2025-61"},
            "seccion": [{"codigo": "5A", "departamento": []}],
        }]}}})


def _summary_without_identifier():
    return json.dumps({"data": {"sumario": {
        "metadatos": {}, "diario": [{"numero": "61", "seccion": []}]}}})


def _client(handler) -> Client:
    """A client with the given transport. `transport=` is what allows it not to pause."""
    return Client(transport=httpx.MockTransport(handler), retries=1)


def _is_summary(request) -> bool:
    return "sumario" in str(request.url)


def _all_good(ids, *, identifier="BOE-S-2025-61"):
    def handler(request):
        if _is_summary(request):
            return httpx.Response(200, content=_summary_json(ids, identifier=identifier).encode())
        return httpx.Response(200, content=NOTICE.encode())
    return handler


def _summary_only(body: str):
    """Serves the summary and nothing else: asking for anything more breaks the test."""
    def handler(request):
        assert _is_summary(request), f"{request.url} should not be asked"
        return httpx.Response(200, content=body.encode())
    return handler


class _Notebook:
    """A `MockTransport` handler like `_all_good` that notes in `requested` which notices were
    asked. Counting INSERTs would not show it: an unchanged document writes nothing."""

    def __init__(self, ids, *, body: str = NOTICE, failing: frozenset[str] = frozenset()) -> None:
        self.ids = ids
        self.body = body
        self.failing = failing
        self.requested: list[str] = []

    def __call__(self, request):
        if _is_summary(request):
            return httpx.Response(200, content=_summary_json(self.ids).encode())
        identifier = str(request.url).rsplit("id=", 1)[-1]
        self.requested.append(identifier)
        if identifier in self.failing:
            return httpx.Response(404, content=b"<response/>")
        return httpx.Response(200, content=self.body.encode())


def _observations(conn, document_id: str) -> list[str]:
    """The `content_hash` of a document's observations, in arrival order. L0 never replaces a
    row, so a new one means it was asked again and had changed."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT content_hash FROM l0_documents"
            " WHERE document_id = %s ORDER BY id",
            (document_id,),
        )
        return [f[0] for f in cur.fetchall()]


def _summaries(conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT document_id FROM l0_documents"
            " WHERE endpoint = %s ORDER BY id", (docs.SUMMARY_ENDPOINT,)
        )
        return [f[0] for f in cur.fetchall()]


class TestACompleteDay:
    def test_it_stores_the_whole_declared_set(self, conn):
        ids = ["BOE-B-2025-1", "BOE-B-2025-2", "BOE-B-2025-3"]
        with _client(_all_good(ids)) as c:
            r = fetch_boe.fetch_day(conn, c, WEDNESDAY)
        assert docs.documents_of(conn, "2025-03-12") == set(ids)
        assert (r.declared, r.stored, r.missing) == (3, 3, [])
        assert (r.without_edition, r.without_5a) == (False, False)
        # The ledger row of an edition requires it.
        assert r.summary_id == "BOE-S-2025-61"

    def test_the_summary_is_written_before_the_notices(self, conn):
        # A crash then leaves a day that describes itself; the other order leaves notices with
        # no declared set.
        ids = ["BOE-B-2025-1"]
        with _client(_all_good(ids)) as c:
            fetch_boe.fetch_day(conn, c, WEDNESDAY)
        with conn.cursor() as cur:
            cur.execute("SELECT endpoint FROM l0_documents ORDER BY id")
            assert [f[0] for f in cur.fetchall()] == ["summary", "notice"]


class TestWhatIsThereIsNotRequestedAgain:
    """Running a collected day again costs one summary, not N+1. These count requests, not
    statements. The skip is per document: a skip per day would freeze a day cut half way."""

    def test_a_day_cut_midway_requests_only_the_rest(self, conn):
        ids = ["BOE-B-2025-1", "BOE-B-2025-2", "BOE-B-2025-3"]

        first = _Notebook(ids, failing=frozenset({"BOE-B-2025-2"}))
        with _client(first) as c:
            cut = fetch_boe.fetch_day(conn, c, WEDNESDAY)
        assert cut.missing == ["BOE-B-2025-2"]

        second = _Notebook(ids)
        with _client(second) as c:
            r = fetch_boe.fetch_day(conn, c, WEDNESDAY)
        assert second.requested == ["BOE-B-2025-2"]
        assert (r.stored, r.missing, r.skipped) == (3, [], 2)

    def test_no_download_waits_with_an_open_transaction(self, conn):
        """With the day half collected and with `--re-observe`: no request leaves with a read
        open in the database."""
        ids = ["BOE-B-2025-1", "BOE-B-2025-2", "BOE-B-2025-3"]
        with _client(_Notebook(ids, failing=frozenset({"BOE-B-2025-2"}))) as c:
            fetch_boe.fetch_day(conn, c, WEDNESDAY)
        conn.commit()

        states = []
        notebook = _Notebook(ids)

        def records_it(request):
            states.append(conn.info.transaction_status)
            return notebook(request)

        for reobserve in (False, True):
            with _client(records_it) as c:
                fetch_boe.fetch_day(conn, c, WEDNESDAY, reobserve=reobserve)
            conn.commit()

        # One summary and the missing notice; one summary and the three.
        assert states == [psycopg.pq.TransactionStatus.IDLE] * 6

    def test_reobserving_requests_them_all_again(self, conn):
        ids = ["BOE-B-2025-1", "BOE-B-2025-2"]

        with _client(_Notebook(ids)) as c:
            fetch_boe.fetch_day(conn, c, WEDNESDAY)

        second = _Notebook(ids)
        with _client(second) as c:
            r = fetch_boe.fetch_day(conn, c, WEDNESDAY, reobserve=True)
        assert second.requested == ids
        # Nothing was skipped, so the operator can see that it happened.
        assert r.skipped == 0

    def test_reobserving_is_the_only_way_to_see_a_correction(self, conn):
        """A stored notice is not asked again, so a correction at source would go unseen. BOE
        corrects by publishing a new document, and there is a flag to force it."""
        ids = ["BOE-B-2025-1"]
        corrected = '<?xml version="1.0"?><documento><metadatos>x</metadatos></documento>'

        with _client(_Notebook(ids)) as c:
            fetch_boe.fetch_day(conn, c, WEDNESDAY)
        assert len(_observations(conn, "BOE-B-2025-1")) == 1

        # By default it is not looked at again.
        with _client(_Notebook(ids, body=corrected)) as c:
            fetch_boe.fetch_day(conn, c, WEDNESDAY)
        assert len(_observations(conn, "BOE-B-2025-1")) == 1

        # Forced, it adds an observation and leaves the previous one.
        with _client(_Notebook(ids, body=corrected)) as c:
            fetch_boe.fetch_day(conn, c, WEDNESDAY, reobserve=True)
        observations = _observations(conn, "BOE-B-2025-1")
        assert len(observations) == 2
        assert observations[0] != observations[1]


class TestIncompleteDayIsNotTakenAsGood:
    """Without these, a run that loses notices and exits 0 would pass everything else.

    A notice the summary declares and answers 404 is missing, never an expected absence, although
    the client raises `ExpectedAbsence` for any 404."""

    @pytest.mark.parametrize("ids, missing", [
        pytest.param(["BOE-B-2025-1", "BOE-B-2025-2"], "BOE-B-2025-2", id="one of two"),
        pytest.param(["BOE-B-2025-1"], "BOE-B-2025-1", id="the only one"),
    ])
    def test_a_failing_notice_leaves_the_day_incomplete(self, conn, ids, missing):
        with _client(_Notebook(ids, failing=frozenset({missing}))) as c:
            r = fetch_boe.fetch_day(conn, c, WEDNESDAY)
        assert r.missing == [missing]
        assert (r.declared, r.stored) == (len(ids), len(ids) - 1)
        assert (r.without_edition, r.without_5a) == (False, False)


class TestErrorEnvelopeIsNotStored:
    def test_a_response_with_200_does_not_reach_disk(self, conn):
        ids = ["BOE-B-2025-1"]

        def handler(request):
            if _is_summary(request):
                return httpx.Response(200, content=_summary_json(ids).encode())
            return httpx.Response(200, content=b"<response><status/></response>")

        with _client(handler) as c:
            with pytest.raises(UnexpectedDocument):
                fetch_boe.fetch_day(conn, c, WEDNESDAY)
        assert docs.documents_of(conn, "2025-03-12") == set()


class TestPublishedDayWithoutSection5A:
    """2025-01-01: an ordinary Wednesday and edition with no 5A. A complete day with zero
    notices, not a day without edition nor a broken one."""

    def test_the_day_is_complete_with_zero_notices_and_keeps_its_summary(self, conn):
        with _client(_summary_only(_summary_without_5a())) as c:
            r = fetch_boe.fetch_day(conn, c, JANUARY_1ST)
        assert (r.declared, r.stored, r.missing) == (0, 0, [])
        # The day published, so the ledger must be able to say which edition it was.
        assert r.summary_id == "BOE-S-2025-1"
        # The stored summary is the proof that there was no contracting.
        assert _summaries(conn) == ["BOE-S-2025-1"]

    def test_it_is_not_confused_with_a_sunday(self, conn):
        with _client(_summary_only(_summary_without_5a())) as c:
            without_5a = fetch_boe.fetch_day(conn, c, JANUARY_1ST)
        with _client(lambda _: httpx.Response(404, content=b"<response/>")) as c:
            sunday = fetch_boe.fetch_day(conn, c, SUNDAY)

        assert (without_5a.without_edition, without_5a.without_5a) == (False, True)
        assert (sunday.without_edition, sunday.without_5a) == (True, False)
        # Sunday left no summary on disk; January 1st did.
        assert _summaries(conn) == ["BOE-S-2025-1"]

class TestUnreadableSummaryIsStillFatal:
    """`NoSection5A` and `UnreadableSummary` are siblings, so that catching the first does not
    catch the second."""

    def test_a_5a_present_and_empty_raises(self, conn):
        # A broken walk must not pass for a quiet day.
        with _client(_summary_only(_summary_with_empty_5a())) as c:
            with pytest.raises(UnreadableSummary):
                fetch_boe.fetch_day(conn, c, WEDNESDAY)

    def test_a_summary_without_identifier_is_not_stored(self, conn):
        # The identifier is required before writing: without it there is no key.
        with _client(_summary_only(_summary_without_identifier())) as c:
            with pytest.raises(UnreadableSummary):
                fetch_boe.fetch_day(conn, c, WEDNESDAY)
        assert _summaries(conn) == []


class TestSummaryThatIsNotJson:
    """A summary that is not JSON is a malformed response, which the sweep records as a
    `failure` of the day."""

    @pytest.mark.parametrize("body", ["<<<", '{"n": ' + "9" * 5000 + "}"],
                             ids=["not JSON", "an integer Python does not convert"])
    def test_it_is_an_invalid_response_naming_the_day_and_is_not_stored(self, conn, body):
        with _client(_summary_only(body)) as c:
            with pytest.raises(InvalidResponse, match="2025-03-12"):
                fetch_boe.fetch_day(conn, c, WEDNESDAY)
        assert _summaries(conn) == []


@pytest.fixture
def run_command(db_connection, monkeypatch, capsys):
    """Runs `_main` against an empty database, so that a `_main` that did not migrate would be
    seen, and a fake BOE."""
    def _run_it(handler, day: date, *flags: str):
        monkeypatch.setattr(fetch_boe, "open_for_writing", open_without_lock(db_connection))
        monkeypatch.setattr(
            fetch_boe, "Client",
            lambda: Client(transport=httpx.MockTransport(handler), retries=1),
        )
        monkeypatch.setattr(
            sys, "argv", ["fetch_boe", *flags, day.isoformat()]
        )
        with pytest.raises(SystemExit) as output:
            fetch_boe._main()
        return output.value.code, capsys.readouterr()

    return _run_it


class TestExitCodes:
    def test_a_day_without_5a_exits_0_and_is_not_read_as_a_sunday(self, run_command):
        code, output = run_command(
            _summary_only(_summary_without_5a()), JANUARY_1ST
        )
        assert code == 0
        # It names the section and the zero, and does not say "no edition".
        assert "without section 5A" in output.out
        assert "0 contracting notices" in output.out
        assert "no edition" not in output.out


class TestRerunIsNotReadAsAnEmptyDay:
    """A re-run asks for nothing and writes nothing, which looks like a day nothing was known
    about. "Already there" and "nothing declared" must not read as one another."""

    def test_it_says_it_was_already_there_not_that_it_was_empty(self, run_command):
        ids = ["BOE-B-2025-1", "BOE-B-2025-2"]
        run_command(_all_good(ids), WEDNESDAY)
        code, output = run_command(_all_good(ids), WEDNESDAY)

        assert code == 0
        assert "2 of 2" in output.out
        assert "2 were already on disk" in output.out
        assert "0 contracting notices" not in output.out
        assert "without section 5A" not in output.out
        assert "no edition" not in output.out

    def test_the_reobserve_flag_arrives_from_the_command_line(self, run_command):
        ids = ["BOE-B-2025-1", "BOE-B-2025-2"]
        run_command(_all_good(ids), WEDNESDAY)

        forced = _Notebook(ids)
        code, output = run_command(forced, WEDNESDAY, "--re-observe")
        assert code == 0
        assert forced.requested == ids
        assert "already on disk" not in output.out

    def test_an_unknown_flag_is_not_taken_for_a_day(self, run_command):
        """A mistyped flag shows the usage instead of a traceback or a silent skip."""
        code, _ = run_command(_all_good(["BOE-B-2025-1"]), WEDNESDAY, "--re-observ")
        # `SystemExit` with a text: the code is the usage, which names the real flag.
        assert "--re-observe" in str(code)
