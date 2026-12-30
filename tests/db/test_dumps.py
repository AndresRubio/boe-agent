"""`db/dumps.py`: dump with `pg_dump`, read the dump whole and rotate the copies; restore
alongside, check the copy, swap databases and repair a half done swap.

The tools are those of the session's container (`tests/support/pg_tools.py`), PostgreSQL 16.
"""

import hashlib
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from boe_agent.db import lock, stored_figures, dumps
from boe_agent.db.connection import connect_db
from boe_agent.db.migrations import DEFAULT_DIRECTORY
from boe_agent.db.dumps import Tools, UnreadableDump
from boe_agent.domain.errors import RunInProgress
from boe_agent.chat import schema
from tests.support.demo_database import ROLES_SQL
from tests.support.connections import database_dsn
from tests.support.pg_tools import container_tools

pytestmark = pytest.mark.db

#: Rows of the probe table: enough for the data to outweigh the index of the dump.
ROWS = 20_000


@pytest.fixture
def tools(container_id: str) -> Tools:
    return container_tools(container_id)


@pytest.fixture
def base_dsn(migrated_connection, container_dsn: str) -> str:
    """The DSN of the test's database: migrated, with a table of `ROWS` rows and other apart."""
    migrated_connection.execute("CREATE TABLE dump_probe (id int PRIMARY KEY, text text)")
    migrated_connection.execute(
        "INSERT INTO dump_probe SELECT n, md5(n::text) FROM generate_series(1, %s) AS n",
        (ROWS,),
    )
    migrated_connection.execute("CREATE TABLE excluded_probe (id int PRIMARY KEY)")
    migrated_connection.execute("INSERT INTO excluded_probe VALUES (1), (2)")
    migrated_connection.commit()
    return database_dsn(container_dsn, migrated_connection.info.dbname)


def _with_password(dsn: str, key: str) -> str:
    fragments = conninfo_to_dict(dsn)
    fragments["password"] = key
    return make_conninfo("", **fragments)


def _run_in_the_container(
    program: list[str], file: Path | None, dsn: str, tools: Tools
) -> subprocess.CompletedProcess[bytes]:
    """Runs `program` with the container's tools, `file` on its standard input."""
    environment = dumps.environment(dsn, tools)
    if file is None:
        return subprocess.run([*tools.prefix, *program], env=environment, capture_output=True)
    with file.open("rb") as stdin:
        return subprocess.run(
            [*tools.prefix, *program], env=environment, stdin=stdin, capture_output=True
        )


def _restore(
    file: Path, dsn: str, tools: Tools
) -> subprocess.CompletedProcess[bytes]:
    """`pg_restore --exit-on-error` of `file` into the database of `dsn`, as the copies do it."""
    base = conninfo_to_dict(dsn)["dbname"]
    return _run_in_the_container(
        ["pg_restore", "--exit-on-error", "-d", str(base)], file, dsn, tools
    )


def _list_databases(file: Path, dsn: str, tools: Tools) -> str:
    done = _run_in_the_container(["pg_restore", "--list"], file, dsn, tools)
    assert done.returncode == 0, done.stderr
    return done.stdout.decode()


def _address_on_its_network(container_id: str) -> str:
    """The container's address on its network, not `127.0.0.1`."""
    done = subprocess.run(
        ["docker", "exec", container_id, "hostname", "-i"], capture_output=True, text=True, check=True
    )
    return done.stdout.split()[0]


def _fresh_database(container_dsn: str) -> Iterator[str]:
    """Creates an empty database and yields its name; drops it at the end."""
    name = f"restored_{uuid.uuid4().hex}"
    admin = connect_db(container_dsn)
    admin.autocommit = True
    try:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        yield name
    finally:
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
        admin.close()


@pytest.fixture
def target_database(container_dsn: str) -> Iterator[str]:
    yield from _fresh_database(container_dsn)


@pytest.fixture
def other_target_database(container_dsn: str) -> Iterator[str]:
    yield from _fresh_database(container_dsn)


def test_dumping_leaves_a_dump_that_reads_whole(base_dsn, tools, tmp_path):
    destination = tmp_path / "boe-5433-20261113T030000Z.dump"

    dump = dumps.dump_to(base_dsn, destination, tools=tools)

    content = destination.read_bytes()
    assert dump.path == destination
    assert dump.byte_count == len(content) > 0
    assert dump.sha256 == hashlib.sha256(content).hexdigest()
    assert list(tmp_path.iterdir()) == [destination]  # no partial left
    dumps.run_check(destination, tools=tools)


def test_a_truncated_dump_does_not_pass_the_full_read(base_dsn, tools, tmp_path):
    whole = tmp_path / "whole.dump"
    dumps.dump_to(base_dsn, whole, tools=tools)
    content = whole.read_bytes()
    cut_short = tmp_path / "cut_short.dump"
    cut_short.write_bytes(content[: len(content) * 9 // 10])

    with pytest.raises(UnreadableDump) as error:
        dumps.run_check(cut_short, tools=tools)

    assert "pg_restore" in str(error.value)


def test_without_privileges_it_restores_where_the_role_is_missing(
    base_dsn, container_dsn, tools, tmp_path, migrated_connection, target_database, other_target_database
):
    role = f"dump_role_{uuid.uuid4().hex[:8]}"
    migrated_connection.autocommit = True
    migrated_connection.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(role)))
    try:
        migrated_connection.execute(
            sql.SQL("GRANT SELECT ON dump_probe TO {}").format(sql.Identifier(role))
        )
        without = tmp_path / "without.dump"
        with_roles = tmp_path / "with.dump"
        dumps.dump_to(base_dsn, without, unprivileged=True, tools=tools)
        dumps.dump_to(base_dsn, with_roles, tools=tools)
    finally:
        migrated_connection.execute(
            sql.SQL("REVOKE ALL ON dump_probe FROM {}").format(sql.Identifier(role))
        )
        migrated_connection.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))

    without_role = _restore(without, database_dsn(container_dsn, target_database), tools)
    with_role = _restore(with_roles, database_dsn(container_dsn, other_target_database), tools)

    assert without_role.returncode == 0, without_role.stderr
    assert with_role.returncode != 0
    assert role in with_role.stderr.decode()


def test_excluding_leaves_the_table_out(base_dsn, tools, tmp_path):
    destination = tmp_path / "boe-5433-20261113T030000Z.dump"

    dumps.dump_to(base_dsn, destination, exclude=("excluded_probe",), tools=tools)

    index = _list_databases(destination, base_dsn, tools)
    assert "dump_probe" in index
    assert "excluded_probe" not in index


def _copies(directory: Path, instants: list[str]) -> list[Path]:
    paths = [directory / f"boe-5433-{instant}.dump" for instant in instants]
    for path in paths:
        path.write_bytes(b"x")
    return paths


INSTANTS = [f"202611{day:02d}T030000Z" for day in range(1, 10)]


def test_tcp_address_reads_the_host_and_the_port():
    assert dumps.tcp_address("postgresql://nobody@127.0.0.1:5434/postgres") == ("127.0.0.1", 5434)
    assert dumps.tcp_address("host=copy.local dbname=postgres") == ("copy.local", 5432)


def test_tcp_address_without_host_or_with_a_socket_gives_no_address():
    """With no TCP host there is no probe: the caller treats any connect error as a failure."""
    assert dumps.tcp_address("dbname=boe") is None
    assert dumps.tcp_address("host=/var/run/postgresql dbname=boe") is None


def test_rotating_keeps_seven_and_does_not_count_the_partials(tmp_path):
    copies = _copies(tmp_path, INSTANTS)
    partial = tmp_path / f"boe-5433-20261110T030000Z.dump{dumps.PARTIAL_SUFFIX}"
    partial.write_bytes(b"x")

    deleted = dumps.rotate(tmp_path)

    assert deleted == tuple(copies[:2])
    assert sorted(tmp_path.iterdir()) == sorted([*copies[2:], partial])


def test_rotating_does_not_touch_a_hand_named_copy(tmp_path):
    copies = _copies(tmp_path, INSTANTS)
    by_hand = tmp_path / "boe-5433-before-x.dump"
    by_hand.write_bytes(b"x")

    deleted = dumps.rotate(tmp_path)

    assert deleted == tuple(copies[:2])
    assert by_hand.exists()
    assert len(list(tmp_path.glob("*.dump"))) == 8  # the last seven and the hand-named one


def test_rotating_with_fewer_copies_than_it_keeps_deletes_nothing(tmp_path):
    copies = _copies(tmp_path, INSTANTS)

    assert dumps.rotate(tmp_path, preserve=12) == ()
    assert sorted(tmp_path.iterdir()) == copies


def test_rotating_refuses_to_keep_fewer_than_one(tmp_path):
    copies = _copies(tmp_path, INSTANTS)

    with pytest.raises(ValueError):
        dumps.rotate(tmp_path, preserve=0)

    assert sorted(tmp_path.iterdir()) == copies


def test_rotating_with_a_new_one_does_not_delete_it_even_if_its_name_sorts_first(tmp_path):
    """The name carries the database's clock: if it runs late, the copy just written sorts first.
    It counts among those preserved and is never deleted."""
    newest = tmp_path / "boe-5433-20200101T000000Z.dump"
    newest.write_bytes(b"x")
    others = _copies(tmp_path, INSTANTS[:8])

    deleted = dumps.rotate(tmp_path, preserve=7, newest=newest)

    assert deleted == tuple(others[:2])
    assert sorted(tmp_path.iterdir()) == sorted([newest, *others[2:]])
    assert len(list(tmp_path.glob("*.dump"))) == 7


def test_deleting_partials_removes_those_of_the_copies_and_nothing_else(tmp_path):
    copies = _copies(tmp_path, INSTANTS[:2])
    partials = [
        tmp_path / f"boe-5433-{INSTANTS[3]}.dump{dumps.PARTIAL_SUFFIX}",
        tmp_path / f"boe-5433-{INSTANTS[4]}.dump{dumps.PARTIAL_SUFFIX}",
    ]
    by_hand = tmp_path / f"boe-5433-before-x.dump{dumps.PARTIAL_SUFFIX}"
    foreign = tmp_path / "notes.txt"
    for path in [*partials, by_hand, foreign]:
        path.write_bytes(b"x")

    removed = dumps.delete_partials(tmp_path)

    assert sorted(removed) == sorted(partials)
    assert sorted(tmp_path.iterdir()) == sorted([*copies, by_hand, foreign])


def test_a_failing_dump_deletes_its_partial_and_does_not_rotate(
    base_dsn, tools, container_id, tmp_path
):
    old = tmp_path / "boe-5433-20261101T030000Z.dump"
    old.write_bytes(b"previous copy")
    foreign = tmp_path / "notes.txt"
    foreign.write_bytes(b"foreign")
    key = "wrong-password-8472"
    bad_dsn = _with_password(base_dsn, key)
    # From 127.0.0.1 the image's server takes any password (`trust`), so the test goes in through
    # the container's network address, which asks for it.
    host = _address_on_its_network(container_id)
    over_its_network = Tools(
        prefix=tools.prefix,
        translate_dsn=lambda dsn: make_conninfo(tools.translate_dsn(dsn), host=host),
    )

    with pytest.raises(UnreadableDump) as error:
        dumps.dump_to(bad_dsn, tmp_path / "boe-5433-20261113T030000Z.dump", tools=over_its_network)

    assert str(error.value).startswith("pg_dump exited with code 1")
    assert "password authentication failed" in str(error.value)
    assert key not in str(error.value)
    assert bad_dsn not in str(error.value)
    assert sorted(tmp_path.iterdir()) == [old, foreign]
    assert old.read_bytes() == b"previous copy"
    assert foreign.read_bytes() == b"foreign"


def test_an_old_partial_neither_counts_nor_gets_in_the_way(base_dsn, tools, tmp_path):
    partial = tmp_path / f"boe-5433-20261113T030000Z.dump{dumps.PARTIAL_SUFFIX}"
    partial.write_bytes(b"left by a dead run" * 1000)
    copies = _copies(tmp_path, INSTANTS[:7])

    assert dumps.rotate(tmp_path) == ()  # seven copies and the partial: no surplus

    destination = tmp_path / "boe-5433-20261113T030000Z.dump"
    dump = dumps.dump_to(base_dsn, destination, tools=tools)

    assert not partial.exists()
    assert dump.byte_count == destination.stat().st_size
    dumps.run_check(destination, tools=tools)
    assert all(copy.exists() for copy in copies)


def test_the_password_does_not_go_in_the_arguments(base_dsn, tools, tmp_path, monkeypatch):
    key = conninfo_to_dict(base_dsn)["password"]
    launched: list[list[str]] = []
    real = subprocess.Popen

    def spy(command, *args, **kwargs):
        launched.append(list(command))
        return real(command, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)

    dumps.dump_to(base_dsn, tmp_path / "boe-5433-20261113T030000Z.dump", tools=tools)

    assert {command[len(tools.prefix)] for command in launched} == {"pg_dump", "pg_restore"}
    assert all(key not in word and base_dsn not in word for command in launched for word in command)


def _tools_that_write(line: str, code: int) -> Tools:
    """Fake tools: an `sh` that writes `line` to standard error and exits with `code`."""
    return Tools(prefix=("sh", "-c", f'echo "{line}" >&2; exit {code}', "sh"))


def test_a_failure_message_carries_program_code_and_the_last_line(tmp_path):
    tools = _tools_that_write("the database does not exist", 3)

    with pytest.raises(UnreadableDump) as error:
        dumps.dump_to(
            "postgresql://u:secret-1234@h:1/d", tmp_path / "x.dump", tools=tools
        )

    assert str(error.value) == "pg_dump exited with code 3: the database does not exist"


def test_a_failure_message_hides_the_line_carrying_the_password_or_the_dsn(tmp_path):
    dsn = "postgresql://u:secret-1234@h:1/d"
    for line in ("failed with secret-1234 inside", f"cannot connect {dsn}"):
        tools = _tools_that_write(line, 3)

        with pytest.raises(UnreadableDump) as error:
            dumps.dump_to(dsn, tmp_path / "x.dump", tools=tools)

        assert str(error.value) == "pg_dump exited with code 3"


def test_a_disk_failure_after_writing_deletes_the_partial_and_warns_without_path(
    base_dsn, tools, tmp_path
):
    """The final `os.replace` fails because `destination` is a directory, the partial written."""
    destination = tmp_path / "boe-5433-20261113T030000Z.dump"
    destination.mkdir()

    with pytest.raises(UnreadableDump) as error:
        dumps.dump_to(base_dsn, destination, tools=tools)

    assert "IsADirectoryError" in str(error.value)
    assert str(tmp_path) not in str(error.value)
    assert list(tmp_path.iterdir()) == [destination]


def test_a_missing_directory_warns_without_the_path(base_dsn, tools, tmp_path):
    destination = tmp_path / "missing" / "boe-5433-20261113T030000Z.dump"

    with pytest.raises(UnreadableDump) as error:
        dumps.dump_to(base_dsn, destination, tools=tools)

    assert "FileNotFoundError" in str(error.value)
    assert str(tmp_path) not in str(error.value)


def test_a_dump_that_does_not_pass_the_read_does_not_replace_the_published_one(tmp_path):
    """A fake `pg_dump` writes junk and a fake `pg_restore` rejects it."""
    script = 'if [ "$1" = pg_dump ]; then echo junk; else cat > /dev/null; exit 1; fi'
    tools = Tools(prefix=("sh", "-c", script, "sh"))
    destination = tmp_path / "boe-5433-20261113T030000Z.dump"
    destination.write_bytes(b"published before")

    with pytest.raises(UnreadableDump) as error:
        dumps.dump_to("postgresql://u:p@h:1/d", destination, tools=tools)

    assert str(error.value).startswith("pg_restore exited with code 1")
    assert destination.read_bytes() == b"published before"
    assert list(tmp_path.iterdir()) == [destination]


def test_the_child_environment_carries_the_connection_and_inherits_no_foreign_key(monkeypatch):
    monkeypatch.setenv("PGPASSWORD", "inherited-key")
    monkeypatch.setenv("PGUSER", "inherited-user")

    with_key = dumps.environment("postgresql://me:my-key@server:6543/my_base")
    without_key = dumps.environment("host=server port=6543 dbname=my_base")

    assert {k: with_key[k] for k in ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE")} == {
        "PGHOST": "server",
        "PGPORT": "6543",
        "PGUSER": "me",
        "PGPASSWORD": "my-key",
        "PGDATABASE": "my_base",
    }
    assert "PGPASSWORD" not in without_key
    assert "PGUSER" not in without_key


# ---------------------------------------------------------------------------
# A failure to launch: the program that never ran, without its path.


def test_checking_a_missing_file_names_the_program_without_the_path(tools, tmp_path):
    missing = tmp_path / "missing.dump"

    with pytest.raises(UnreadableDump) as error:
        dumps.run_check(missing, tools=tools)

    assert str(error.value).startswith("pg_restore did not start")
    assert "FileNotFoundError" in str(error.value)
    assert str(tmp_path) not in str(error.value)


def test_dumping_without_the_tool_names_the_program(tmp_path):
    without_tool = Tools(prefix=(str(tmp_path / "no-docker"),))

    with pytest.raises(UnreadableDump) as error:
        dumps.dump_to("postgresql://u:secret-1234@h:1/d", tmp_path / "x.dump", tools=without_tool)

    assert str(error.value).startswith("pg_dump did not start")
    assert "FileNotFoundError" in str(error.value)
    assert str(tmp_path) not in str(error.value)
    assert "secret-1234" not in str(error.value)
    assert list(tmp_path.iterdir()) == []  # not even the partial


# ---------------------------------------------------------------------------
# Restore alongside, check the copy, swap and repair.
#
# Each test has its own database name in the session's cluster: `<base>` is served, `<base>_new`
# restored and `<base>_old` set aside. The origin is a migrated copy with a row in each table
# `COPY_ACCOUNTS` counts; the served database has other `work_queue` rows, which tell which of
# the two `<base>` serves.

#: The `work_queue` rows of the origin and of the database served before.
NEW_ONES = [("bdns", "2025-01-01"), ("bdns", "2025-01-02"), ("bdns", "2025-01-03")]
OLD_ONES = [("boe", "2024-12-31")]

#: A row (or those of `NEW_ONES`) in each table the copy counts.
SOURCE_SEEDING = (
    """INSERT INTO grants (id, grant_code, grant_date, registration_date, beneficiary_nif,
           beneficiary_raw, person_id, face_amount, aid_equivalent, aid_exceeds_face_amount,
           instrument, instrument_raw, call_id, call_number, call_title,
           level1, level2, level3, has_project, content_hash, row_hash, source_url,
           parser_version)
       VALUES (900000, 'V900000', '2025-01-15', '2025-01-16', 'Q2866001G', 'ENTIDAD BENEFICIARIA',
           5543201, 100.00, 100.00, false, 1, 'SUBVENCION', 1, 'NC1', 'CONVOCATORIA', 'ESTADO',
           'MINISTERIO DE X', 'DIRECCION GENERAL DE Y', false, repeat('a', 64), repeat('a', 64),
           'https://fixture/dumps', 'test-dumps')""",
    """INSERT INTO contracts (document_id, awardee_raw, awardee_nif,
           award_amount, buyer_nif, buyer_raw, buyer_nuts, department_code,
           department_raw, row_hash, source_url, parser_version)
       VALUES ('BOE-B-2025-9000', 'Suministros de Prueba, S.A.', 'A08435356', 1000.00,
           'Q2826000H', 'ORGANO DE PRUEBA', 'ES300', 'E05108', 'MINISTERIO DE PRUEBA',
           repeat('b', 64), 'https://fixture/dumps', 'test-dumps')""",
    """INSERT INTO entities (person_id, preferred_name, preferred_name_source)
       VALUES (5543201, 'ENTIDAD BENEFICIARIA', 'bdns')""",
    """INSERT INTO entity_names (entity_key, name_raw, source, occurrences)
       VALUES ('idp:5543201', 'ENTIDAD BENEFICIARIA', 'bdns', 1)""",
    """INSERT INTO buyers (buyer_nif, department_code, policy_domain, current_contracts,
           current_award_amount, spellings)
       VALUES ('Q2826000H', NULL, 0, 0, 0, 1)""",
    """INSERT INTO grantors (level1, level2, level3, current_grants,
           current_aid_equivalent, spellings)
       VALUES ('estado', 'ministerio de x', NULL, 0, 0, 1)""",
    "INSERT INTO work_queue (source, day_window) VALUES "
    + ", ".join(f"('{source}', '{day_window}')" for source, day_window in NEW_ONES),
    """INSERT INTO runs (machine, image, started_at, today, weekly, result, alerts, tallies)
       VALUES ('mac', 'test-image', now(), current_date, false, 'up_to_date', '{}', '{}')""",
)

#: How to take one unit of each tally out of the copy: a row less, or a current one less.
ONE_FEWER = {
    "current grants": ("UPDATE grants SET valid_to = now()",),
    "current contracts": ("UPDATE contracts SET valid_to = now()",),
    "entities": ("DELETE FROM entity_names", "DELETE FROM entities"),
    "buyers": ("DELETE FROM buyers",),
    "grantors": ("DELETE FROM grantors",),
    "work_queue": ("DELETE FROM work_queue WHERE day_window = '2025-01-03'",),
    "runs": ("DELETE FROM runs",),
}


def _new_database(base: str) -> str:
    return f"{base}_new"


def _old_database(base: str) -> str:
    return f"{base}_old"


def _administer(container_dsn: str, *commands: sql.Composed) -> None:
    """Runs `commands` outside any transaction, from the container's database."""
    admin = connect_db(container_dsn)
    admin.autocommit = True
    try:
        for statement in commands:
            admin.execute(statement)
    finally:
        admin.close()


def _create(container_dsn: str, name: str, template: str) -> None:
    _administer(
        container_dsn,
        sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)),
    )


def _delete(container_dsn: str, *names: str) -> None:
    _administer(
        container_dsn,
        *(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(n)) for n in names),
    )


def _rename(container_dsn: str, old_name: str, new_name: str) -> None:
    _administer(
        container_dsn,
        sql.SQL("ALTER DATABASE {} RENAME TO {}").format(sql.Identifier(old_name), sql.Identifier(new_name)),
    )


def _close_connections(container_dsn: str, name: str) -> None:
    """Leaves `name` as a stopped swap leaves it: refusing connections."""
    _administer(
        container_dsn,
        sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS false").format(sql.Identifier(name)),
    )


def _in_the_database(container_dsn: str, name: str, *commands: str) -> None:
    """Runs `commands` on database `name` in one transaction and commits it."""
    conn = connect_db(database_dsn(container_dsn, name))
    try:
        for statement in commands:
            conn.execute(statement)
        conn.commit()
    finally:
        conn.close()


def _databases(container_dsn: str, base: str) -> dict[str, bool]:
    """Which of `<base>`, `<base>_new` and `<base>_old` exist, and if they accept connections."""
    admin = connect_db(container_dsn)
    try:
        rows = admin.execute(
            "SELECT datname, datallowconn FROM pg_database WHERE datname = ANY(%s)",
            ([base, _new_database(base), _old_database(base)],),
        ).fetchall()
    finally:
        admin.close()
    return dict(rows)


def _rows_even_if_it_does_not_accept(container_dsn: str, name: str) -> list[tuple[str, str]]:
    """The `_rows` of a database that may refuse connections, opening it first."""
    _administer(
        container_dsn,
        sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS true").format(sql.Identifier(name)),
    )
    return _rows(container_dsn, name)


def _rows(container_dsn: str, name: str) -> list[tuple[str, str]]:
    """The `work_queue` rows of database `name`: they tell which of the two it is."""
    conn = connect_db(database_dsn(container_dsn, name))
    try:
        return conn.execute("SELECT source, day_window FROM work_queue ORDER BY 1, 2").fetchall()
    finally:
        conn.close()


@pytest.fixture
def origin(container_dsn: str, migrated_template: str) -> Iterator[str]:
    """A migrated database with a row in each counted table and nobody connected."""
    name = f"origin_{uuid.uuid4().hex[:12]}"
    _create(container_dsn, name, migrated_template)
    try:
        _in_the_database(container_dsn, name, *SOURCE_SEEDING)
        yield name
    finally:
        _delete(container_dsn, name)


@pytest.fixture
def base(container_dsn: str) -> Iterator[str]:
    """The name of the test's served database; drops it, its `_new` and its `_old` at the end."""
    name = f"copy_{uuid.uuid4().hex[:12]}"
    try:
        yield name
    finally:
        _delete(container_dsn, name, _new_database(name), _old_database(name))


def _serve_an_earlier_copy(container_dsn: str, template: str, name: str) -> None:
    """Creates `name` migrated with the `OLD_ONES` rows: the database that was served."""
    _create(container_dsn, name, template)
    _in_the_database(
        container_dsn, name,
        "INSERT INTO work_queue (source, day_window) VALUES "
        + ", ".join(f"('{source}', '{day_window}')" for source, day_window in OLD_ONES),
    )


@pytest.fixture
def served(container_dsn: str, migrated_template: str, base: str) -> str:
    """`<base>` served with the `OLD_ONES` rows."""
    _serve_an_earlier_copy(container_dsn, migrated_template, base)
    return base


@pytest.fixture
def listing(container_dsn: str, served: str, origin: str) -> str:
    """`<base>` served and `<base>_new`, a copy of the origin, ready for the swap."""
    _create(container_dsn, _new_database(served), origin)
    return served


@pytest.fixture
def source_dump(container_dsn, origin, tools, tmp_path) -> Path:
    """The dump of the origin, as the demo's: without `chunk` and without privileges."""
    destination = tmp_path / "boe_demo.dump"
    dumps.dump_to(
        database_dsn(container_dsn, origin), destination,
        exclude=("chunk",), unprivileged=True, tools=tools,
    )
    return destination


def _check(container_dsn: str, origin: str, new: str) -> None:
    source_conn = connect_db(database_dsn(container_dsn, origin))
    new_conn = connect_db(database_dsn(container_dsn, new))
    try:
        dumps.check_copy(source_conn, new_conn, DEFAULT_DIRECTORY)
    finally:
        source_conn.close()
        new_conn.close()


def _reads_grants_like_the_pages(container_dsn: str, name: str) -> int:
    conn = connect_db(database_dsn(container_dsn, name))
    try:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(schema.PAGES_ROLE)))
        row = conn.execute("SELECT count(*) FROM public.grants").fetchone()
        assert row is not None
        return int(row[0])
    finally:
        conn.close()


def test_restore_check_and_swap_leave_the_new_database_with_its_roles(
    container_dsn, served, origin, source_dump, tools
):
    dumps.restore_alongside(
        container_dsn, source_dump, roles=ROLES_SQL, base=served, tools=tools
    )
    _check(container_dsn, origin, _new_database(served))
    assert dumps.swap(container_dsn, base=served) is True

    assert _rows(container_dsn, served) == NEW_ONES
    assert _reads_grants_like_the_pages(container_dsn, served) == 1
    assert _databases(container_dsn, served) == {served: True}
    assert _emptied_and_analyzed(container_dsn, served, "grants")


def _emptied_and_analyzed(container_dsn: str, name: str, table_name: str) -> bool:
    """Whether `table_name` had a manual `VACUUM` and `ANALYZE` (autovacuum uses other columns)."""
    conn = connect_db(database_dsn(container_dsn, name))
    try:
        row = conn.execute(
            "SELECT last_vacuum IS NOT NULL AND last_analyze IS NOT NULL"
            " FROM pg_stat_user_tables WHERE relname = %s",
            (table_name,),
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    return bool(row[0])


@pytest.mark.parametrize("tally", sorted(ONE_FEWER))
def test_one_row_fewer_is_a_different_copy_and_the_database_goes_on(container_dsn, listing, origin, tally):
    _in_the_database(container_dsn, _new_database(listing), *ONE_FEWER[tally])

    with pytest.raises(dumps.DifferentCopy) as error:
        _check(container_dsn, origin, _new_database(listing))

    assert str(error.value).startswith(f"{tally}: ")
    assert _rows(container_dsn, listing) == OLD_ONES
    assert _databases(container_dsn, listing) == {listing: True, _new_database(listing): True}


def test_every_tally_has_a_case():
    assert [name for name, _ in dumps.COPY_ACCOUNTS] == [
        *ONE_FEWER, "migrations",
    ]


def test_a_source_with_other_migrations_is_a_different_copy(container_dsn, listing, origin):
    """The copy matches the code and the origin does not: the `migrations` tally says so."""
    _in_the_database(
        container_dsn, origin,
        "DELETE FROM migrations WHERE version = (SELECT max(version) FROM migrations)",
    )

    with pytest.raises(dumps.DifferentCopy) as error:
        _check(container_dsn, origin, _new_database(listing))

    assert str(error.value).startswith("migrations: ")


def test_a_copy_with_a_pending_migration_is_a_different_copy(container_dsn, listing, origin):
    last = sorted(p.stem for p in DEFAULT_DIRECTORY.glob("*.sql"))[-1]
    _in_the_database(container_dsn, _new_database(listing), f"DELETE FROM migrations WHERE version = '{last}'")

    with pytest.raises(dumps.DifferentCopy) as error:
        _check(container_dsn, origin, _new_database(listing))

    assert "pending" in str(error.value)
    assert last in str(error.value)


def test_checking_a_copy_refuses_an_unfilled_materialized_view(
    container_dsn, listing, origin
):
    # In this order, so that the catalogue does not return them already sorted.
    _in_the_database(
        container_dsn, _new_database(listing),
        "REFRESH MATERIALIZED VIEW mv_metric_sme WITH NO DATA",
        "REFRESH MATERIALIZED VIEW mv_metric_overlap WITH NO DATA",
    )

    with pytest.raises(dumps.DifferentCopy) as error:
        _check(container_dsn, origin, _new_database(listing))

    assert str(error.value) == (
        "unfilled materialized views in the copy:"
        " mv_metric_overlap, mv_metric_sme"
    )


def _without_differences(conn: psycopg.Connection, view_name: str) -> bool:
    """Whether the materialized view of `view_name` holds the same rows as the view."""
    live = sql.Identifier(view_name)
    stored_name = sql.Identifier(stored_figures.stored_name(view_name))
    query = sql.SQL(
        "SELECT NOT EXISTS (SELECT * FROM {0} EXCEPT ALL SELECT * FROM {1})"
        " AND NOT EXISTS (SELECT * FROM {1} EXCEPT ALL SELECT * FROM {0})"
    ).format(live, stored_name)
    row = conn.execute(query).fetchone()
    assert row is not None
    return bool(row[0])


def test_restoring_a_dump_recomputes_the_materialized_views(
    container_dsn, origin, source_dump, tools, target_database
):
    """The origin was seeded after migrating, so its `mv_` views are stale."""
    destination = database_dsn(container_dsn, target_database)

    done = _restore(source_dump, destination, tools)

    assert done.returncode == 0, done.stderr
    with connect_db(database_dsn(container_dsn, origin)) as conn:
        assert not _without_differences(conn, "v_coverage")
    with connect_db(destination) as conn:
        for view_name in stored_figures.STORED_VIEWS:
            assert _without_differences(conn, view_name), view_name


def test_checking_a_copy_leaves_no_open_transactions(container_dsn, listing, origin):
    source_conn = connect_db(database_dsn(container_dsn, origin))
    new_conn = connect_db(database_dsn(container_dsn, _new_database(listing)))
    try:
        dumps.check_copy(source_conn, new_conn, DEFAULT_DIRECTORY)

        idle = psycopg.pq.TransactionStatus.IDLE
        assert source_conn.info.transaction_status == idle
        assert new_conn.info.transaction_status == idle
    finally:
        source_conn.close()
        new_conn.close()


def test_swapping_with_the_lock_taken_renames_nothing(container_dsn, listing):
    other = connect_db(database_dsn(container_dsn, listing))
    try:
        lock.take(other)

        with pytest.raises(RunInProgress):
            dumps.swap(container_dsn, base=listing)

        assert _databases(container_dsn, listing) == {listing: True, _new_database(listing): True}
        assert _rows(container_dsn, listing) == OLD_ONES
    finally:
        other.close()


def test_swapping_terminates_the_database_sessions(container_dsn, listing):
    visitor = connect_db(database_dsn(container_dsn, listing))
    visitor.autocommit = True
    visitor.execute("SELECT 1")
    try:
        dumps.swap(container_dsn, base=listing)

        assert _rows(container_dsn, listing) == NEW_ONES
        assert _databases(container_dsn, listing) == {listing: True}
        with pytest.raises(psycopg.OperationalError):
            visitor.execute("SELECT 1")
    finally:
        visitor.close()


def test_an_open_session_on_the_new_database_does_not_hold_back_the_swap(container_dsn, listing):
    open_session = connect_db(database_dsn(container_dsn, _new_database(listing)))
    open_session.autocommit = True
    open_session.execute("SELECT 1")
    try:
        dumps.swap(container_dsn, base=listing)

        assert _rows(container_dsn, listing) == NEW_ONES
        assert _databases(container_dsn, listing) == {listing: True}
    finally:
        open_session.close()


def test_a_failure_while_restoring_leaves_the_served_database(
    container_dsn, served, source_dump, tools, tmp_path
):
    content = source_dump.read_bytes()
    cut_short = tmp_path / "cut_short.dump"
    cut_short.write_bytes(content[: len(content) * 9 // 10])

    with pytest.raises(UnreadableDump) as error:
        dumps.restore_alongside(
            container_dsn, cut_short, roles=ROLES_SQL, base=served, tools=tools
        )

    assert str(error.value).startswith("pg_restore exited with code 1")
    assert _rows(container_dsn, served) == OLD_ONES
    assert _databases(container_dsn, served) == {served: True}


def test_restoring_drops_a_leftover_new_one(
    container_dsn, served, origin, source_dump, tools, migrated_template
):
    _create(container_dsn, _new_database(served), migrated_template)

    dumps.restore_alongside(
        container_dsn, source_dump, roles=ROLES_SQL, base=served, tools=tools
    )

    assert _rows(container_dsn, _new_database(served)) == NEW_ONES


def _second_rename(base: str) -> sql.Composed:
    return sql.SQL("ALTER DATABASE {} RENAME TO {}").format(
        sql.Identifier(_new_database(base)), sql.Identifier(base)
    )


def test_a_swap_failing_between_the_two_renames_returns_the_database(
    container_dsn, listing, monkeypatch
):
    real = dumps._execute

    def fails_the_second(admin, statement):
        if statement.as_string(admin) == _second_rename(listing).as_string(admin):
            raise psycopg.OperationalError("injected failure on the second rename")
        real(admin, statement)

    monkeypatch.setattr(dumps, "_execute", fails_the_second)

    with pytest.raises(psycopg.OperationalError, match="injected failure"):
        dumps.swap(container_dsn, base=listing)

    assert _rows(container_dsn, listing) == OLD_ONES
    assert _databases(container_dsn, listing) == {listing: True, _new_database(listing): True}


def _does_not_answer(dsn: str) -> None:
    raise psycopg.OperationalError("injected failure: the database does not answer")


def test_a_swap_failing_after_the_two_renames_returns_the_database(
    container_dsn, listing, monkeypatch
):
    monkeypatch.setattr(dumps, "_answer", _does_not_answer)

    with pytest.raises(psycopg.OperationalError, match="injected failure"):
        dumps.swap(container_dsn, base=listing)

    # The one that did not answer stays closed to visitors until the next restore drops it.
    assert _databases(container_dsn, listing) == {listing: True, _new_database(listing): False}
    assert _rows(container_dsn, listing) == OLD_ONES
    assert _rows_even_if_it_does_not_accept(container_dsn, _new_database(listing)) == NEW_ONES


def test_a_failure_dropping_the_old_one_does_not_undo_a_done_swap(
    container_dsn, listing, monkeypatch
):
    """A failed last step of `swap` is no failure of the swap: it returns `False`, the new one
    serves, the old one stays and the next `repair` drops it."""
    real = dumps._execute
    drop_the_old = dumps._delete(_old_database(listing)).as_string()

    def fails_dropping_the_old_one(admin, statement):
        if statement.as_string(admin) == drop_the_old:
            raise psycopg.errors.ObjectInUse("injected failure dropping the old one")
        real(admin, statement)

    monkeypatch.setattr(dumps, "_execute", fails_dropping_the_old_one)

    assert dumps.swap(container_dsn, base=listing) is False

    assert _rows(container_dsn, listing) == NEW_ONES
    assert _databases(container_dsn, listing) == {listing: True, _old_database(listing): False}  # the old one stays closed
    monkeypatch.setattr(dumps, "_execute", real)
    assert dumps.repair(container_dsn, base=listing) == (f"{listing} answers: {_old_database(listing)} dropped",)
    assert _databases(container_dsn, listing) == {listing: True}


def test_repairing_over_a_clean_database_does_nothing(container_dsn, served):
    assert dumps.repair(container_dsn, base=served) == ()
    assert _databases(container_dsn, served) == {served: True}


def _stopped_between_the_renames(container_dsn, template, origin, base):
    """Only `<base>_old`, refusing connections, and `<base>_new` not yet renamed."""
    _serve_an_earlier_copy(container_dsn, template, base)
    _close_connections(container_dsn, base)
    _rename(container_dsn, base, _old_database(base))
    _create(container_dsn, _new_database(base), origin)
    return OLD_ONES, ("is called", "accepts connections again")


def _stopped_before_dropping(container_dsn, template, origin, base):
    """`<base>` is already the new one and answers; `<base>_old` is still there."""
    _serve_an_earlier_copy(container_dsn, template, _old_database(base))
    _close_connections(container_dsn, _old_database(base))
    _create(container_dsn, base, origin)
    return NEW_ONES, ("dropped",)


def _stopped_before_the_first_rename(container_dsn, template, origin, base):
    """Only `<base>`, refusing connections."""
    _serve_an_earlier_copy(container_dsn, template, base)
    _close_connections(container_dsn, base)
    return OLD_ONES, ("accepts connections again",)


@pytest.mark.parametrize(
    "leave",
    (_stopped_between_the_renames, _stopped_before_dropping, _stopped_before_the_first_rename),
    ids=lambda leave: leave.__name__.removeprefix("_"),
)
def test_repairing_undoes_a_half_done_swap(
    container_dsn, migrated_template, origin, base, source_dump, tools, leave
):
    rows, expected = leave(container_dsn, migrated_template, origin, base)

    lines = dumps.repair(container_dsn, base=base)

    assert _rows(container_dsn, base) == rows
    assert _databases(container_dsn, base).get(base) is True
    assert _old_database(base) not in _databases(container_dsn, base)
    assert len(lines) == len(expected)
    assert all(text in line for text, line in zip(expected, lines, strict=True))
    assert all(base in line for line in lines)

    dumps.restore_alongside(
        container_dsn, source_dump, roles=ROLES_SQL, base=base, tools=tools
    )
    dumps.swap(container_dsn, base=base)

    assert _rows(container_dsn, base) == NEW_ONES
    assert _databases(container_dsn, base) == {base: True}


def test_repairing_goes_back_to_the_old_one_if_the_new_one_does_not_answer(
    container_dsn, migrated_template, origin, base, monkeypatch
):
    _stopped_before_dropping(container_dsn, migrated_template, origin, base)
    monkeypatch.setattr(dumps, "_answer", _does_not_answer)
    visitor = connect_db(database_dsn(container_dsn, base))
    visitor.autocommit = True
    visitor.execute("SELECT 1")
    try:
        lines = dumps.repair(container_dsn, base=base)

        with pytest.raises(psycopg.OperationalError):
            visitor.execute("SELECT 1")
    finally:
        visitor.close()

    assert _databases(container_dsn, base) == {base: True, _new_database(base): False}
    assert _rows(container_dsn, base) == OLD_ONES
    assert _rows_even_if_it_does_not_accept(container_dsn, _new_database(base)) == NEW_ONES
    assert len(lines) == 1
    assert "did not answer" in lines[0]


def test_restoring_first_repairs_a_half_done_swap(
    container_dsn, migrated_template, origin, base, source_dump, tools
):
    """With no `repair` by hand: the leftover `<base>_old` does not stop the next swap."""
    _stopped_before_dropping(container_dsn, migrated_template, origin, base)

    dumps.restore_alongside(
        container_dsn, source_dump, roles=ROLES_SQL, base=base, tools=tools
    )
    dumps.swap(container_dsn, base=base)

    assert _rows(container_dsn, base) == NEW_ONES
    assert _databases(container_dsn, base) == {base: True}


#: The statements of `swap` before its renames, by how their text starts.
BEFORE_THE_RENAMES = {
    "close": lambda base: f'ALTER DATABASE "{base}" ALLOW_CONNECTIONS false',
    "terminate": lambda base: "SELECT pg_terminate_backend",
    "first_rename": lambda base: f'ALTER DATABASE "{base}" RENAME TO "{_old_database(base)}"',
}


@pytest.mark.parametrize("step", list(BEFORE_THE_RENAMES))
def test_a_swap_failing_before_the_renames_leaves_the_database(
    container_dsn, listing, monkeypatch, step
):
    real = dumps._execute
    start = BEFORE_THE_RENAMES[step](listing)

    def fails_at_step(admin, statement):
        if statement.as_string(admin).startswith(start):
            raise psycopg.OperationalError("injected failure before the renames")
        real(admin, statement)

    monkeypatch.setattr(dumps, "_execute", fails_at_step)

    with pytest.raises(psycopg.OperationalError, match="injected failure"):
        dumps.swap(container_dsn, base=listing)

    assert _databases(container_dsn, listing) == {listing: True}
    assert _rows(container_dsn, listing) == OLD_ONES


def test_swapping_closes_the_database_before_renaming_it(container_dsn, listing, monkeypatch):
    """No new session can get in between terminating them and the first rename."""
    real = dumps._execute
    first_rename = BEFORE_THE_RENAMES["first_rename"](listing)
    rejected: list[bool] = []

    def spy(admin, statement):
        if statement.as_string(admin) == first_rename:
            try:
                dumps._answer(database_dsn(container_dsn, listing))
            except psycopg.OperationalError:
                rejected.append(True)
            else:
                rejected.append(False)
        real(admin, statement)

    monkeypatch.setattr(dumps, "_execute", spy)

    dumps.swap(container_dsn, base=listing)

    assert rejected == [True]
    assert _rows(container_dsn, listing) == NEW_ONES


def test_swapping_opens_a_new_one_that_did_not_accept_connections(container_dsn, listing):
    """A closed `<base>_new`, as a revert to the old one leaves it, serves open after the swap."""
    _close_connections(container_dsn, _new_database(listing))

    dumps.swap(container_dsn, base=listing)

    assert _databases(container_dsn, listing) == {listing: True}
    assert _rows(container_dsn, listing) == NEW_ONES
