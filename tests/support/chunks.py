"""Which shard of the suite each CI job runs (docs/testing.md#ci).

`tests/conftest.py` applies it and `.github/workflows/checks.yml` lists the jobs.
"""

import re
import zlib

#: `N/M` runs shard N of M. Unset, the whole suite.
SHARD_VARIABLE = "BOE_AGENT_TEST_SHARD"

_SHAPE = re.compile(r"([1-9][0-9]*)/([1-9][0-9]*)")


def read_shard(value: str | None) -> tuple[int, int] | None:
    """`"2/4"` gives `(2, 4)` and `None` gives `None`. Anything else raises `ValueError`,
    since a job that ran no shard of its own would pass without testing it."""
    if value is None:
        return None
    shape = _SHAPE.fullmatch(value)
    if shape is None or int(shape[1]) > int(shape[2]):
        raise ValueError(f"{SHARD_VARIABLE} must be N/M with 1 <= N <= M, and it is {value!r}")
    return int(shape[1]), int(shape[2])


def belongs(nodeid: str, number: int, total: int) -> bool:
    """Whether `nodeid` falls in shard `number` of `total`, by its name alone. `crc32` and
    not `hash`, which changes between processes while every worker and job must agree."""
    return zlib.crc32(nodeid.encode("utf-8")) % total == number - 1
