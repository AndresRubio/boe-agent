"""Read-only report of `v_coverage`: `python -m boe_agent.commands.coverage [YYYY-MM [YYYY-MM]]`.

No month means everything loaded, one month means that one, and two mean from one to
the other, both included. A bad period exits 2 with the usage before connecting.

- No migration is applied: that freezes its checksum, which is the owner's call.
- A row is `numerator/denominator = percentage  [population]`, never a lone percentage.
- A bad figure still exits 0. An incomplete schema exits 2, because no figure was read.
- The command reads the live view; only `read_coverage(saved=True)` reads `mv_coverage`.

The figures and periods are explained in docs/coverage-and-metrics.md.
"""


from boe_agent.db.stored_figures import stored_name
from boe_agent.db.connection import connect_db
from boe_agent.domain.share import Share
from boe_agent.db.reading import read, read_several
from boe_agent.db.migrations import IncompleteSchema
from boe_agent.domain.period import DATES_LINE, Period, InvalidPeriod, read_period

#: The base tables `v_coverage` reads, not only the view: a half-migrated schema would otherwise fail later
#: with another error. `call_routes`, `v_call_route` and `l0_documents` are left out on purpose: the view
#: cannot exist without them, and listing them would widen the page role's grants (`chat/schema.PAGE_RELATIONS`).
REQUIRED_TABLES = (
    "v_coverage",
    "grants",
    "quarantine",
    "l0_pages",
    "contracts",
    "contract_quarantine",
    "buyers",
    "boe_observations",
    "entities",
    "v_swept_windows",
    "work_queue",
)

#: What reading the stored figure needs.
STORED_REQUIRED_TABLES: tuple[str, ...] = (stored_name("v_coverage"),)


def _query(relation: str) -> str:
    # DESC puts grants before contracts.
    return f"SELECT * FROM {relation} ORDER BY ledger DESC, figure, day_window NULLS FIRST"


QUERY = _query("v_coverage")

#: What `v_coverage` appends to the population of an unwindowed row that followed the period. A copy of the
#: literal in the view, held to it by `tests/db/test_coverage_text.py`.
PERIOD_MARKER = ", in the period"

USAGE = (
    "usage: python -m boe_agent.commands.coverage [YYYY-MM [YYYY-MM]]"
    "   (no months: everything loaded; one: that month; two: from one to the other, both included)"
)


def read_coverage(
    conn, period: Period | None = None, *, saved: bool = False
) -> list[tuple]:
    """The rows of `v_coverage` in report order, limited to `period` if one is given.

    `saved` reads `mv_coverage`, but only without a period: stored figures do not follow one. Raises
    `IncompleteSchema` if a table is missing. Transaction: rolled back."""
    if period is None:
        # `read` and not `read_several`, which needs a connection with no open transaction.
        if saved:
            return read(conn, tables=STORED_REQUIRED_TABLES,
                        query=_query(stored_name("v_coverage")))
        return read(conn, tables=REQUIRED_TABLES, query=QUERY)
    return read_several(conn, tables=REQUIRED_TABLES, queries={"coverage": (QUERY, None)},
                        adjustments=period.adjustments())["coverage"]


def lines(rows) -> list[str]:
    """Each row as `ledger/figure[/window]: numerator/denominator = percentage  [population]`."""
    output = []
    for ledger, figure, day_window, numerator, denominator, population in rows:
        share = Share(numerator, denominator, population)
        label = f"{ledger}/{figure}" if day_window is None else f"{ledger}/{figure}/{day_window}"
        percentage = (
            "no denominator" if share.percentage is None else f"{share.percentage:.3f}%"
        )
        output.append(
            f"{label}: {share.numerator}/{share.denominator} = "
            f"{percentage}  [{share.population}]"
        )
    return output


#: The figure of the BDNS months swept, as the view writes it.
SWEPT_MONTHS_FIGURE = "windows of the month swept"

#: The figure of the BOE days with a summary, as the view writes it.
DAYS_WITH_SUMMARY_FIGURE = "summary completeness"

#: What the line of a requested month without data says.
NOT_CHECKED = "these are not zeros, the data has not been looked at"


def _month_runs(months, with_data) -> list[tuple[str, str, int, bool]]:
    """`months` (consecutive `YYYY-MM`) as runs `(first, last, size, has_data)`.

    A month with data stands alone and consecutive months without it are one run: a period can ask for
    tens of thousands of months, and the report must stay as long as what is loaded."""
    runs: list[list] = []
    for month in months:
        if month in with_data:
            runs.append([month, month, 1, True])
        elif runs and not runs[-1][3]:
            runs[-1][1] = month
            runs[-1][2] += 1
        else:
            runs.append([month, month, 1, False])
    return [(first, last, size, has_data) for first, last, size, has_data in runs]


def _no_data_line(ledger: str, figure: str, first: str, last: str, size: int, missing: str) -> str:
    """The line of a run of requested months without data."""
    months = first if size == 1 else f"{first}..{last} ({size} months)"
    return f"{ledger}/{figure}/{months}: {missing}; {NOT_CHECKED}"


def period_lines(rows, months=None) -> list[str]:
    """What the data covers: the swept months of grants and the BOE days with a summary.

    With `months`, only those, and a requested month without data gets a line of its own saying so,
    because `first..last` would otherwise read as continuous. `rows` are the windowed coverage rows."""
    sweeps = [row for row in rows if row[0] == "grants"]
    observed = [row for row in rows if row[0] == "contracts"]
    output = ["period swept [grants]:"]
    contract_gaps: list[str] = []
    if months is None:
        output.extend(lines(sweeps) if sweeps else ["   none"])
    else:
        by_month = {row[2]: row for row in sweeps}
        for first, last, size, has_data in _month_runs(months, by_month):
            if has_data:
                output.extend(lines([by_month[first]]))
            else:
                output.append(_no_data_line(
                    "grants", SWEPT_MONTHS_FIGURE, first, last, size, "no swept window"))
        requested = set(months)
        observed = [row for row in observed if row[2][:7] in requested]
        with_summary = {row[2][:7] for row in observed}
        contract_gaps = [
            _no_data_line("contracts", DAYS_WITH_SUMMARY_FIGURE, first, last, size,
                          "no window with a summary")
            for first, last, size, has_data in _month_runs(months, with_summary)
            if not has_data
        ]
    if observed:
        output.append(
            f"period observed [contracts]: {len(observed)} windows with a summary,"
            f" {observed[0][2]}..{observed[-1][2]}"
        )
    else:
        output.append("period observed [contracts]: no window with a summary")
    output.extend(contract_gaps)
    return output


def _period_gaps(rows, months) -> list[str]:
    """A line per run of requested months without data, so a `0/0` is not read as a zero.

    `rows` hold only the windows of the period, so the gaps need no other query."""
    sweeps = {row[2] for row in rows if row[0] == "grants" and row[1] == SWEPT_MONTHS_FIGURE}
    with_summary = {
        row[2][:7] for row in rows
        if row[0] == "contracts" and row[1] == DAYS_WITH_SUMMARY_FIGURE and row[2] is not None
    }
    output = [
        _no_data_line("grants", SWEPT_MONTHS_FIGURE, first, last, size, "no swept window")
        for first, last, size, has_data in _month_runs(months, sweeps)
        if not has_data
    ]
    output.extend(
        _no_data_line("contracts", DAYS_WITH_SUMMARY_FIGURE, first, last, size,
                      "no window with a summary")
        for first, last, size, has_data in _month_runs(months, with_summary)
        if not has_data
    )
    return output


def coverage_lines(rows, period: Period | None = None) -> list[str]:
    """What the command prints: `lines(rows)`, and with a period its header, `DATES_LINE` and the
    months without data."""
    if period is None:
        return lines(rows)
    return [f"## period: {period.caption()}", DATES_LINE, *lines(rows),
            *_period_gaps(rows, period.months())]


def inform(rows) -> None:
    """Prints `lines(rows)`."""
    for line in lines(rows):
        print(line)


def _main(argv: list[str] | None = None) -> None:
    """Prints the coverage of the `BOE_AGENT_DSN` database. Exits 2 on a bad period or an incomplete
    schema. Transaction: rolled back."""
    import sys

    try:
        period = read_period(sys.argv[1:] if argv is None else argv)
    except InvalidPeriod as exc:
        print(f"{exc}\n{USAGE}", file=sys.stderr)
        raise SystemExit(2) from exc
    conn = connect_db()
    try:
        rows = read_coverage(conn, period)
    except IncompleteSchema as exc:
        print(f"cannot read the coverage: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()

    for line in coverage_lines(rows, period):
        print(line)


if __name__ == "__main__":
    import sys

    from boe_agent.commands import event_log

    event_log.run_command("coverage", _main, usage=USAGE, arguments=sys.argv[1:])
