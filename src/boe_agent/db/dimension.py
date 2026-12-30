"""The two batch guards of the derived dimensions (`entities`, `grantors`, `buyers`):
an empty or shrunken pass is not written.

Invariants:
- No flag skips them.
- They run before any write, so after they raise the caller's transaction is usable
  and the dimension intact.
- The message names the dimension: all three share these classes.
"""

from __future__ import annotations

from boe_agent.domain.errors import HardStop


class EmptyDimension(HardStop):
    """The projection came out empty and applying it would zero a dimension that holds
    counts. A freshly migrated database is not this error, or the first run of all
    could never happen."""


class ShrunkDimension(HardStop):
    """The pass would keep fewer current counts than the dimension's threshold allows.

    If the loss is real, check it against the source and apply it as a deliberate
    change, never by lowering the threshold."""


def verify_not_empty(
    keys: int,
    *,
    current_rows: int,
    sustained: int,
    with_current: str,
    without_current: str,
) -> None:
    """Raises `EmptyDimension` if the pass brings no key and either the ledger has
    current rows (`with_current`: the projection failed) or the dimension holds
    counts (`without_current`: the ledger was buried)."""
    if keys:
        return
    if current_rows > 0:
        raise EmptyDimension(with_current)
    if sustained > 0:
        raise EmptyDimension(without_current)


def surviving_counts(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    """Per key, what is left of what there was: `min(before, after)`.

    A key merely staying in the batch is not enough, and a new key does not make up
    for one that sinks."""
    return {key: min(occurrences, after.get(key, 0)) for key, occurrences in before.items()}


def verify_not_shrunk(
    survivors: int,
    previous: int,
    *,
    threshold: float,
    threshold_name: str,
    keeps: str,
    detail: str = "",
) -> None:
    """Raises `ShrunkDimension` if `survivors` is below `threshold` of `previous`.
    `keeps` opens the message: which counts the pass keeps, of which dimension."""
    if survivors >= threshold * previous:
        return
    raise ShrunkDimension(
        f"{keeps}, below the {threshold:.0%} that {threshold_name} requires."
        f"{detail} Nothing is written: a stale dimension is better than an emptied "
        f"one. No flag skips this"
    )
