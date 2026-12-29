"""The time limit of each `pg_dump` and `pg_restore`.

No database or Docker: the tools are a Python process placed in `Tools.prefix`, which ignores the
`pg_dump -Fc ...` arguments after it and runs its own script.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

from boe_agent.db import dumps
from boe_agent.db.dumps import Tools, UnreadableDump

#: A program silent for a minute.
HUNG = (sys.executable, "-c", "import time; time.sleep(60)")

#: A program that ends at once and writes to its output.
FAST = (sys.executable, "-c", "import sys; sys.stdout.write('PGDMP')")

#: The tests' limit, and how long catching it may take with Python's start-up.
TIMEOUT = 1.0
TEST_CAP = 20.0

DSN = "postgresql://u:secret-password@127.0.0.1:1/x"


def _hung() -> Tools:
    return Tools(prefix=HUNG, time_limit=TIMEOUT)


def _timers() -> set[threading.Thread]:
    return {thread for thread in threading.enumerate() if isinstance(thread, threading.Timer)}


def test_the_default_timeout_is_half_an_hour():
    assert dumps.TOOL_TIMEOUT == 1800
    assert Tools().time_limit == dumps.TOOL_TIMEOUT
    assert dumps.IN_IMAGE.time_limit == dumps.TOOL_TIMEOUT


def test_a_pg_dump_that_does_not_finish_is_killed_and_leaves_no_partial(tmp_path: Path):
    destination = tmp_path / "boe.dump"
    since = time.monotonic()

    with pytest.raises(UnreadableDump) as failure:
        dumps.dump_to(DSN, destination, tools=_hung())

    assert time.monotonic() - since < TEST_CAP
    assert str(failure.value) == "pg_dump ran over its 1 s limit"
    assert not destination.exists()
    assert list(tmp_path.iterdir()) == []


def test_the_timeout_message_quotes_neither_the_dsn_nor_the_password(tmp_path: Path):
    with pytest.raises(UnreadableDump) as failure:
        dumps.dump_to(DSN, tmp_path / "boe.dump", tools=_hung())

    assert "secret-password" not in str(failure.value)
    assert DSN not in str(failure.value)


def test_a_pg_dump_that_finishes_in_time_is_not_killed_by_the_timer(tmp_path: Path):
    destination = tmp_path / "boe.dump"

    dump = dumps.dump_to(DSN, destination, tools=Tools(prefix=FAST, time_limit=30))

    assert dump.byte_count == len(b"PGDMP")
    assert destination.read_bytes() == b"PGDMP"


def test_the_timer_is_cancelled_when_the_dump_finishes(tmp_path: Path):
    before = _timers()

    dumps.dump_to(DSN, tmp_path / "boe.dump", tools=Tools(prefix=FAST, time_limit=30))

    assert _timers() - before == set()


def test_the_timer_is_cancelled_even_if_the_dump_fails(tmp_path: Path):
    before = _timers()
    failing = Tools(prefix=(sys.executable, "-c", "import sys; sys.exit(3)"), time_limit=30)

    with pytest.raises(UnreadableDump, match="code 3"):
        dumps.dump_to(DSN, tmp_path / "boe.dump", tools=failing)

    assert _timers() - before == set()


def test_checking_kills_a_pg_restore_that_does_not_finish(tmp_path: Path):
    file = tmp_path / "boe.dump"
    file.write_bytes(b"PGDMP")
    since = time.monotonic()

    with pytest.raises(UnreadableDump) as failure:
        dumps.run_check(file, tools=_hung())

    assert time.monotonic() - since < TEST_CAP
    assert str(failure.value) == "pg_restore ran over its 1 s limit"


def test_a_pg_restore_that_finishes_in_time_passes(tmp_path: Path):
    file = tmp_path / "boe.dump"
    file.write_bytes(b"PGDMP")

    dumps.run_check(file, tools=Tools(prefix=FAST, time_limit=30))


def test_the_pg_restore_of_the_restore_also_has_a_timeout(tmp_path: Path):
    file = tmp_path / "boe.dump"
    file.write_bytes(b"PGDMP")

    with pytest.raises(UnreadableDump, match="pg_restore ran over its 1 s limit"):
        dumps._pg_restore(["--exit-on-error", "-d", "x_new"], file, {}, (DSN,), _hung())
