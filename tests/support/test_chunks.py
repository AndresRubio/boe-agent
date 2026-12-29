"""Each test falls in exactly one shard, so the CI jobs add up to the whole suite."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support.chunks import SHARD_VARIABLE, read_shard, belongs

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = "tests/guards"
IDS = [f"tests/x.py::test_{i}" for i in range(4000)]


def test_without_the_variable_there_is_no_shard() -> None:
    assert read_shard(None) is None


@pytest.mark.parametrize("value, chunk", (("1/1", (1, 1)), ("2/4", (2, 4)), ("4/4", (4, 4)),
                                          ("10/12", (10, 12))))
def test_it_reads_the_number_and_the_total(value: str, chunk: tuple[int, int]) -> None:
    assert read_shard(value) == chunk


@pytest.mark.parametrize("bad", ("", "4", "/4", "2/", "0/4", "5/4", "1/0", "a/b", "1/4 ", " 1/4",
                                 "-1/4", "1/4/4", "01/4", "1/04"))
def test_a_malformed_value_is_refused_naming_the_variable(bad: str) -> None:
    with pytest.raises(ValueError, match=SHARD_VARIABLE):
        read_shard(bad)


def test_each_test_falls_in_exactly_one_shard() -> None:
    for nodeid in IDS:
        assert sum(belongs(nodeid, n, 4) for n in (1, 2, 3, 4)) == 1, nodeid


def test_a_test_shard_is_the_same_in_any_process() -> None:
    """Pinned by hand: `hash()` changes between processes, and then tests would fall in no
    shard or in two."""
    assert [n for n in (1, 2, 3, 4) if belongs("tests/x.py::test_0", n, 4)] == [1]


def test_the_shards_come_out_even() -> None:
    """A shard holding nearly everything would shorten nothing."""
    for n in (1, 2, 3, 4):
        assert 900 < sum(belongs(nodeid, n, 4) for nodeid in IDS) < 1100


def _pytest(chunk: str | None, *arguments: str) -> subprocess.CompletedProcess[str]:
    """The real pytest, without the variable unless asked: in a CI job this process has it."""
    environment = {key: value for key, value in os.environ.items() if key != SHARD_VARIABLE}
    if chunk is not None:
        environment[SHARD_VARIABLE] = chunk
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *arguments, SAMPLE],
        cwd=ROOT, env=environment, capture_output=True, text=True,
    )


def _ids(chunk: str | None) -> set[str]:
    output = _pytest(chunk, "--collect-only", "-q").stdout
    return {line for line in output.splitlines() if "::" in line}


def test_the_shards_add_up_to_the_whole_collection_without_repeats() -> None:
    whole = _ids(None)
    one, two = _ids("1/2"), _ids("2/2")
    assert whole, "the sample collected no test"
    assert one | two == whole
    assert not one & two


def test_a_shard_says_how_many_tests_it_leaves_out() -> None:
    """Without workers, for whoever repeats a shard locally. xdist does not count them."""
    outside = len(_ids(None)) - len(_ids("1/2"))
    assert f"({outside} deselected)" in _pytest("1/2", "--collect-only", "-q").stdout


@pytest.mark.parametrize("workers", ((), ("-n", "2")), ids=("without_workers", "with_workers"))
def test_a_malformed_shard_stops_the_run_with_its_message(workers: tuple[str, ...]) -> None:
    """With workers too: failing only at collection, xdist ended in an `INTERNALERROR` with
    exit code 3 after 14 s (measured 2026-11-04)."""
    run = _pytest("5/4", *workers)
    assert run.returncode == pytest.ExitCode.USAGE_ERROR
    assert SHARD_VARIABLE in run.stderr
