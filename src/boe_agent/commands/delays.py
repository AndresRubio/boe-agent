"""Read-only report of publication delays: `python -m boe_agent.commands.delays`.

- Every delay line carries its horizon and swept days: a percentile cannot be read without them.
- A percentile that reaches the horizon is marked as censored.
- Grantors are ordered by number of grants, never by delay, and no delay is compared with a legal
  deadline: which one applies is not settled.
- Delay lines carry no percentage. The companion figures cover everything loaded.
- The command reads the live `v_coverage`; only `read_delays(saved=True)` reads `mv_coverage`.
  The delays themselves are always live.
- Exits 2 naming what an incomplete schema lacks. Applies no migration.

The figures are explained in docs/coverage-and-metrics.md.
"""

from typing import NamedTuple

from boe_agent.commands.metrics import companion_lines, companions_query
from boe_agent.db.connection import connect_db
from boe_agent.domain.share import Share
from boe_agent.db.reading import read_several
from boe_agent.db.stored_figures import stored_name
from boe_agent.db.migrations import IncompleteSchema

#: The relations the queries name and the base tables under them. This list is also part of the page role's
#: grants (`PAGE_RELATIONS`).
REQUIRED_TABLES = (
    "v_publication_delay",
    "v_swept_windows",
    "v_grantor_delay",
    "v_coverage",
    "grants",
    "l0_pages",
    "grantors",
    "grantor_spellings",
)

#: What reading the companion figures from the stored view needs: `mv_coverage` where `v_coverage` was.
STORED_REQUIRED_TABLES = tuple(
    stored_name(table) if table == "v_coverage" else table for table in REQUIRED_TABLES)

QUERY = "SELECT * FROM v_publication_delay ORDER BY month"

#: The delay per grantor with its three name levels, in report order: by size and then by id.
BY_GRANTOR_QUERY = (
    "SELECT r.month, r.grantor_id, c.level1, c.level2, c.level3, r.grants,"
    " r.min_delay, r.delay_p50, r.delay_p90, r.max_delay, r.horizon_days,"
    " r.p90_censored"
    " FROM v_grantor_delay r JOIN grantors c ON c.id = r.grantor_id"
    " ORDER BY r.month, r.grants DESC, r.grantor_id"
)

#: Grantor rows each month's section prints.
MAX_ROWS = 20

#: The label of the share printed under a cut section. `web/shape.py` imports it to draw it as neutral.
SNAPSHOT_LABEL = f"grants in the {MAX_ROWS} rows"

BY_GRANTOR_COLUMNS = (
    "grantor_id", "grantor", "grants", "min_delay", "delay_p50",
    "delay_p90", "max_delay", "p90_censored",
)

USAGE = (
    "usage: python -m boe_agent.commands.delays\n"
    "  (no arguments; only reads the BOE_AGENT_DSN database and applies no migrations)"
)


class Reading(NamedTuple):
    """Everything the report reads, from one snapshot."""

    months: list[tuple]
    by_grantor: list[tuple]
    companions: list[tuple]


def read_delays(conn, *, saved: bool = False) -> Reading:
    """The months, the delay per grantor and the companion figures, in one read-only transaction, so a
    section's counts and its month's come from the same data.

    `saved` reads the companion figures from `mv_coverage`, which is as old as the copy. The delays are
    live either way. Raises `IncompleteSchema` if something is missing. Does not close `conn`."""
    coverage_relation = stored_name("v_coverage") if saved else "v_coverage"
    rows_read = read_several(
        conn, tables=STORED_REQUIRED_TABLES if saved else REQUIRED_TABLES, queries={
            "months": (QUERY, None),
            "by_grantor": (BY_GRANTOR_QUERY, None),
            "companions": (companions_query(coverage_relation), None),
        })
    return Reading(rows_read["months"], rows_read["by_grantor"], rows_read["companions"])


def _horizon(horizon_days) -> str:
    return (
        "horizon without swept windows"
        if horizon_days is None
        else f"horizon {horizon_days} days"
    )


def _censoring(p90_censored) -> str:
    return "-" if p90_censored is None else ("yes" if p90_censored else "no")


def _grantors(n: int) -> str:
    return f"{n} grantor" if n == 1 else f"{n} grantors"


def _section(month_row: tuple, rows: list[tuple]) -> list[str]:
    """One month's section: header, columns, at most `MAX_ROWS` rows and, when cut, the footer and the
    share of the month's grants that the rows shown hold."""
    month, grants, *_, swept_windows, days_in_month, horizon_days, _ = month_row
    with_grantor = sum(row[5] for row in rows)
    output = [
        f"## delay per grantor, {month}: {_grantors(len(rows))} with"
        f" {with_grantor}/{grants} of the month's grants; {_horizon(horizon_days)}"
        f" [{swept_windows}/{days_in_month} swept windows]"
    ]
    if not rows:
        return output + ["   (no rows)"]
    output.append("   " + " · ".join(BY_GRANTOR_COLUMNS))
    shown = rows[:MAX_ROWS]
    for (_, grantor_id, level1, level2, level3, n, min_delay, delay_p50,
         delay_p90, max_delay, _, p90_censored) in shown:
        name = " › ".join(level for level in (level1, level2, level3) if level)
        output.append(
            f"   {grantor_id} · {name} · {n} · {min_delay} · {delay_p50}"
            f" · {delay_p90} · {max_delay} · {_censoring(p90_censored)}"
        )
    if len(rows) > MAX_ROWS:
        share = Share(sum(row[5] for row in shown), with_grantor,
                      "grants of the month with a grantor")
        percentage = "no denominator" if share.percentage is None else f"{share.percentage:.3f}%"
        output += [
            f"   … and {len(rows) - MAX_ROWS} more rows",
            f"   {SNAPSHOT_LABEL}: {share.numerator}/{share.denominator}"
            f" = {percentage}  [{share.population}]",
        ]
    return output


def delay_lines(reading: Reading) -> list[str]:
    """A line per award month, then a section per month and the companion figures of grants."""
    output = []
    for (
        month,
        grants,
        min_delay,
        delay_p50,
        delay_p90,
        max_delay,
        swept_windows,
        days_in_month,
        horizon_days,
        p90_censored,
    ) in reading.months:
        horizon = _horizon(horizon_days)
        line = (
            f"{month}: {grants} grants, delay min {min_delay}"
            f" · p50 {delay_p50} · p90 {delay_p90} · max {max_delay} days;"
            f" {horizon} [{swept_windows}/{days_in_month} swept windows]"
        )
        if p90_censored:
            line += " · p90 CENSORED"
        output.append(line)
    for month_row in reading.months:
        output += _section(month_row, [row for row in reading.by_grantor if row[0] == month_row[0]])
    return output + companion_lines("grants", reading.companions)


def _inform(reading: Reading) -> None:
    """Prints `delay_lines(reading)`."""
    for line in delay_lines(reading):
        print(line)


def _main() -> None:
    """Prints the delays of the `BOE_AGENT_DSN` database. Exits 2 on an incomplete schema."""
    import sys

    conn = connect_db()
    try:
        reading = read_delays(conn)
    except IncompleteSchema as exc:
        print(f"cannot read the delays: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()

    _inform(reading)


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("delays", _main, usage=USAGE)
