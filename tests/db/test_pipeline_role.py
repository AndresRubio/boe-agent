"""`deploy/pipeline_role.sql`: the role the pipeline runs as reads, inserts and updates, and does
not create, alter, delete or write `migrations`.

Both halves are proved by running the pipeline's write paths as that role, not by looking at
`information_schema`. The script runs untouched; the fixture sets the password apart, as the
owner does.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx
import pytest
from psycopg import errors, sql

from boe_agent.commands import queue
from boe_agent.commands.grantors import project_grantors
from boe_agent.commands import project_boe
from boe_agent.commands.project import project_range
from boe_agent.db import lock, runs, migrations, dumps
from boe_agent.db import queue as db_queue
from boe_agent.db.connection import connect_db
from boe_agent.db.entities import project_entities
from boe_agent.db.migrations import DEFAULT_DIRECTORY
from boe_agent.db.buyers import project_buyers
from boe_agent.db.routes import classify_routes
from boe_agent.sources.bdns import is_natural_person
from boe_agent.network.client import Client
from tests.support.demo_database import PASSWORD, role_dsn
from tests.support.pg_tools import container_tools
from tests.support import grants_server
from tests.commands.test_sweep import JANUARY_30, FakeSource
from tests.db.test_runs import _run, _source
from tests.commands.test_project_boe import DAY_WINDOW as BOE_DAY
from tests.db.test_buyers import MEASURED_BUYERS, _seed_contracts
from tests.db.test_dumps import _list_databases
from tests.support.day_in_l0 import load_instrument_taxonomy

pytestmark = pytest.mark.db

ROLE = "boe_pipeline"
FIXTURES = Path(__file__).parents[1] / "fixtures" / "boe"
SCRIPT = Path(__file__).parents[2] / "deploy" / "pipeline_role.sql"


@pytest.fixture
def base(migrated_connection, container_dsn):
    """`(owner, role)`: two connections to a migrated database where the owner ran
    `pipeline_role.sql`, set the password, loaded the instrument taxonomy and seeded a contract."""
    owner = migrated_connection
    # Before 15 PUBLIC could create in `public`, and the `CREATE TABLE` refusal would prove
    # nothing.
    assert owner.info.server_version >= 150000, owner.info.server_version
    # As in the demo copies, PUBLIC runs neither lock nor any function of `public`, so only the
    # script's GRANT EXECUTE gives them to the role.
    owner.execute(
        "REVOKE EXECUTE ON FUNCTION pg_catalog.pg_try_advisory_lock(bigint),"
        " pg_catalog.pg_advisory_xact_lock(bigint) FROM PUBLIC"
    )
    owner.execute("REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC")
    owner.execute(SCRIPT.read_text(encoding="utf-8"))
    owner.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(ROLE), sql.Literal(PASSWORD)))
    load_instrument_taxonomy(owner)
    _seed_contracts(owner, MEASURED_BUYERS)
    owner.commit()
    role = connect_db(role_dsn(container_dsn, owner.info.dbname, ROLE))
    try:
        yield owner, role
    finally:
        role.close()


def _source_with_five_records(day) -> FakeSource:
    """A source serving five organisation records of the real fixture, dated on `day`."""
    records = [
        {**r, "fechaConcesion": day.isoformat()}
        for r in grants_server.day_records()
        if not is_natural_person(r)
    ][:5]
    return FakeSource({day.isoformat(): records})


class _OneDayBoe:
    """A fake BOE of `BOE_DAY`: the measured summary of that day and the XML of each notice."""

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/sumario/" in url:
            body = (FIXTURES / "summary-20250312.json").read_bytes()
        else:
            identifier = url.rsplit("id=", 1)[-1]
            body = (FIXTURES / "notices" / f"{identifier}.xml").read_bytes()
        return httpx.Response(200, content=body)


def _client(source) -> Client:
    return Client(transport=httpx.MockTransport(source.handler), retries=1)


def _one_pass_with_its_projection(role) -> None:
    day = JANUARY_30
    db_queue.enqueue(role, source="bdns", day_windows=[day.isoformat()])
    role.commit()
    with _client(_source_with_five_records(day)) as client:
        queue.process(role, client, source="bdns", maximum=None)
    project_range(role, day, day)


def _one_boe_pass_with_its_projection(role) -> None:
    db_queue.enqueue(role, source="boe", day_windows=[BOE_DAY])
    role.commit()
    with _client(_OneDayBoe()) as client:
        queue.process(role, client, source="boe", maximum=None)
    day = date.fromisoformat(BOE_DAY)
    project_boe.project_range(role, day, day)


def test_it_takes_the_lock_and_reads_the_schema_state(base):
    _, role = base
    lock.take(role)
    assert migrations.state(role, DEFAULT_DIRECTORY) == ((), (), ())


def test_a_queue_pass_and_the_projection_of_its_day(base):
    owner, role = base
    _one_pass_with_its_projection(role)

    state = owner.execute(
        "SELECT state FROM work_queue WHERE source = 'bdns' AND day_window = %s",
        (JANUARY_30.isoformat(),),
    ).fetchall()
    current_rows = owner.execute("SELECT count(*) FROM grants WHERE valid_to IS NULL").fetchone()
    assert state == [("done",)]
    assert current_rows == (5,)


def test_a_boe_pass_and_the_projection_of_its_day(base):
    owner, role = base
    _one_boe_pass_with_its_projection(role)

    state = owner.execute(
        "SELECT state FROM work_queue WHERE source = 'boe' AND day_window = %s",
        (BOE_DAY,),
    ).fetchall()
    documents = owner.execute("SELECT count(*) FROM l0_documents").fetchone()[0]
    contracts = owner.execute(
        "SELECT count(*) FROM contracts WHERE valid_to IS NULL"
        " AND document_id IN (SELECT document_id FROM l0_documents)"
    ).fetchone()[0]
    assert state == [("done",)]
    assert documents >= 46  # the notices of the measured summary, at least
    assert contracts > 0


def test_the_four_recomputations(base):
    owner, role = base
    _one_pass_with_its_projection(role)

    entities = project_entities(role)
    role.commit()
    grantors = project_grantors(role)
    role.commit()
    routes = classify_routes(role)
    role.commit()
    buyers = project_buyers(role)
    role.commit()

    # Each recomputation wrote: its table holds rows as seen by the owner.
    assert entities.entities_new > 0
    assert grantors.grantors_new > 0
    assert routes.new > 0
    assert buyers.buyers_new > 0
    for table_name, expected in (
        ("entities", entities.entities_new),
        ("grantors", grantors.grantors_new),
        ("call_routes", routes.new),
        ("buyers", buyers.buyers_new),
    ):
        assert owner.execute(f"SELECT count(*) FROM {table_name}").fetchone() == (expected,), table_name


def test_it_dumps_the_whole_database_with_its_privileges(base, container_dsn, container_id, tmp_path):
    """The run backs up the database as this role: `pg_dump` reads every table and sequence, and
    the dump carries the privileges (its `ACL` entries)."""
    owner, _ = base
    _one_boe_pass_with_its_projection(owner)
    dsn = role_dsn(container_dsn, owner.info.dbname, ROLE)
    tools = container_tools(container_id)
    destination = tmp_path / "boe-5433-20261113T030000Z.dump"

    dump = dumps.dump_to(dsn, destination, tools=tools)

    assert dump.byte_count == destination.stat().st_size > 0
    assert " ACL " in _list_databases(destination, dsn, tools)


def test_it_records_a_run(base):
    owner, role = base
    run_id = runs.register(role, _run(), (_source("bdns"), _source("boe")))
    assert owner.execute("SELECT id FROM runs").fetchall() == [(run_id,)]


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE x (a int)",
        "ALTER TABLE work_queue ADD COLUMN x int",
        "DELETE FROM work_queue",
        "TRUNCATE work_queue",
        "INSERT INTO migrations (version, checksum) VALUES ('9999_x', 'x')",
        "UPDATE migrations SET checksum = 'x'",
    ],
)
def test_it_neither_creates_alters_nor_drops(base, statement):
    _, role = base
    with pytest.raises(errors.InsufficientPrivilege):
        role.execute(statement)
    role.rollback()


def test_a_table_created_later_by_the_owner_reaches_it(base):
    owner, role = base
    owner.execute("CREATE TABLE later_table (id serial, a int)")
    owner.commit()

    role.execute("INSERT INTO later_table (a) VALUES (7)")
    role.commit()

    assert role.execute("SELECT id, a FROM later_table").fetchall() == [(1, 7)]
    for statement in ("DELETE FROM later_table", "TRUNCATE later_table"):
        with pytest.raises(errors.InsufficientPrivilege):
            role.execute(statement)
        role.rollback()


def test_a_function_created_later_by_the_owner_reaches_it(base):
    owner, role = base
    # Without this PUBLIC runs every new function and the script's default right would not show.
    owner.execute("ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC")
    owner.execute("CREATE FUNCTION later_function() RETURNS int LANGUAGE sql AS 'SELECT 7'")
    owner.commit()

    assert role.execute("SELECT later_function()").fetchone() == (7,)


@pytest.mark.parametrize(
    "extra_right",
    [
        "GRANT CREATE ON SCHEMA public TO PUBLIC",
        "GRANT INSERT ON migrations TO PUBLIC",
        "GRANT UPDATE ON migrations TO PUBLIC",
        "GRANT DELETE ON work_queue TO PUBLIC",
        "GRANT TRUNCATE ON work_queue TO PUBLIC",
    ],
)
def test_the_file_fails_if_the_role_keeps_a_right_it_should_not(base, extra_right):
    """The final guard sees what arrives through PUBLIC, which revoking from the role misses."""
    owner, _ = base
    owner.execute(extra_right)
    with pytest.raises(errors.RaiseException):
        owner.execute(SCRIPT.read_text(encoding="utf-8"))
    owner.rollback()


def test_the_file_can_be_run_twice(base):
    owner, _ = base
    owner.execute(SCRIPT.read_text(encoding="utf-8"))
    owner.commit()
