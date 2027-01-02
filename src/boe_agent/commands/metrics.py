"""Read-only report of the `v_metric_*` views, each followed by its companion figures.

Usage: `python -m boe_agent.commands.metrics [YYYY-MM [YYYY-MM]]`, the months of `coverage`.

- The `## period:` block comes first, and a requested month without data is named.
- No share is a lone percentage, and no view comes out without its companion figures.
- What cannot be computed is named at the end, never printed as zero.
- The award route is a range per class with each test month's error below, never summed.
- Exits 2 on an incomplete schema or an unusable test file. Applies no migration.
- The command reads the live views; only `read_metrics(saved=True)` reads the `mv_` ones.

The views and the rules for reading them are in docs/coverage-and-metrics.md.
"""

import sys
from collections.abc import Sequence
from typing import NamedTuple

from boe_agent.commands.coverage import PERIOD_MARKER, period_lines
from boe_agent.db.stored_figures import STORED_VIEWS, stored_name
from boe_agent.db.connection import connect_db
from boe_agent.domain.share import Share
from boe_agent.db.dossier import PERIOD_FIGURES, period_query
from boe_agent.db.reading import read_several
from boe_agent.db.migrations import IncompleteSchema
from boe_agent.domain.route_classifier import VERSION, Evaluation, evaluate
from boe_agent.domain.commitments import COMMITMENTS_LABEL

# `web/app.py` reaches the period names through this module.
from boe_agent.domain.period import DATES_LINE, Period, InvalidPeriod, read_period
from boe_agent.domain.award_route import (
    UnlabelledSet,
    load_test_set,
    load_february_test_set,
)

#: The version the packaged test sets measured. Another `VERSION` does not inherit its error, so neither the
#: error nor the range is printed for it.
TEST_SET_VERSION = "regex-v1"

#: The views, in report order.
VIEWS = (
    "v_metric_grantor_concentration",
    "v_metric_beneficiary_dependency",
    "v_metric_repeated_pairs",
    "v_metric_composition",
    "v_metric_month_end",
    "v_metric_buyer_concentration",
    "v_metric_buyer_concentration_top3",
    "v_metric_awardee_dependency",
    "v_metric_buyer_awardee_pairs",
    "v_metric_overlap",
    "v_metric_procedure",
    "v_metric_cpv",
    "v_metric_sme",
    "v_metric_route",
)

#: The views, both coverage views and the base tables they read. This list is also the page role's grants, so
#: the helper views `v_notice_cpv` and `v_sme_award` stay out: they are read with their owner's rights.
REQUIRED_TABLES = VIEWS + (
    "v_coverage",
    "v_coverage_pages",
    "grants",
    "grantors",
    "grantor_spellings",
    "entities",
    "contracts",
    "buyers",
    "v_call_route",
    "call_routes",
)

#: What reading the stored figures needs.
STORED_REQUIRED_TABLES: tuple[str, ...] = tuple(
    stored_name(v) for v in (*VIEWS, "v_coverage", "v_coverage_pages"))

#: The ledgers of each view, for the header of an empty one: it still has companion figures.
LEDGERS = {
    "v_metric_grantor_concentration": ("grants",),
    "v_metric_beneficiary_dependency": ("grants",),
    "v_metric_repeated_pairs": ("grants",),
    "v_metric_composition": ("grants", "contracts"),
    "v_metric_month_end": ("grants",),
    "v_metric_buyer_concentration": ("contracts",),
    "v_metric_buyer_concentration_top3": ("contracts",),
    "v_metric_awardee_dependency": ("contracts",),
    "v_metric_buyer_awardee_pairs": ("contracts",),
    "v_metric_overlap": ("contracts",),
    "v_metric_procedure": ("contracts",),
    "v_metric_cpv": ("contracts",),
    "v_metric_sme": ("contracts",),
    "v_metric_route": ("grants",),
}

#: The columns after `ledger` and the row order of each view. Money goes largest first so that `MAX_ROWS`
#: keeps the largest figures, and the key breaks ties. The two ledgers are not summed even to sort.
#:
#: `shared_euros` is the money of lots with several awardees. Per buyer it is the part of `euros` no awardee
#: splits. Per awardee or pair each shared lot counts once per awardee, so it is never added up.
#: In `v_metric_cpv` one notice counts under each of its codes, so its rows do not add up either.
COLUMNS = {
    "v_metric_grantor_concentration": (
        ("grantor_id", "grants", "beneficiaries", "euros",
         "top1_euros", "top3_euros", "hhi"), "euros DESC NULLS LAST, grantor_id"),
    "v_metric_beneficiary_dependency": (
        ("key", "grants", "grantors", "euros",
         "main_grantor_euros", "main_grantor"), "euros DESC NULLS LAST, key"),
    "v_metric_repeated_pairs": (
        ("grantor_id", "key", "grants", "distinct_months", "euros"),
        "euros DESC NULLS LAST, grantor_id, key"),
    "v_metric_composition": (
        ("axis", "value", "rows", "euros"), "ledger DESC, axis, euros DESC NULLS LAST, value"),  # DESC: grants first
    "v_metric_month_end": (
        ("month", "grants", "euros", "last_day_euros", "last_3_days_euros"), "month"),
    "v_metric_buyer_concentration": (
        ("buyer_nif", "contracts", "awardees", "euros", "unkeyed_euros",
         "top1_euros", "hhi", "shared_euros"), "euros DESC NULLS LAST, buyer_nif"),
    "v_metric_buyer_concentration_top3": (
        ("buyer_nif", "awardees", "euros", "top3_euros"),
        "euros DESC NULLS LAST, buyer_nif"),
    "v_metric_awardee_dependency": (
        ("nif", "contracts", "buyers", "euros", "main_buyer_euros", "main_buyer",
         "shared_euros"), "euros DESC NULLS LAST, nif"),
    "v_metric_buyer_awardee_pairs": (
        ("buyer_nif", "nif", "contracts", "notices", "distinct_months", "euros",
         "shared_euros"), "euros DESC NULLS LAST, buyer_nif, nif"),
    "v_metric_overlap": (
        ("nif", "contracts", "contracts_euros", "grants", "grants_euros",
         "shared_euros"),
        "contracts_euros DESC NULLS LAST, grants_euros DESC NULLS LAST, nif"),
    "v_metric_procedure": (
        ("procedure_code", "procedures_raw", "notices", "lots", "euros",
         "unkeyed_euros"), "euros DESC NULLS LAST, procedure_code"),
    "v_metric_cpv": (
        ("cpv_code", "cpv_labels", "notices", "lots", "euros"),
        "euros DESC NULLS LAST, cpv_code"),
    "v_metric_sme": (
        ("buyer_nif", "contracts", "sme_contracts", "lots", "sme_lots", "euros",
         "sme_lots_euros", "mixed_lots_euros"), "euros DESC NULLS LAST, buyer_nif"),
    "v_metric_route": (
        ("version", "level1", "calls", "euros",
         "direct_award_calls", "direct_award_euros",
         "r5_calls", "r5_euros", "r6_calls", "r6_euros",
         "competitive_calls", "competitive_euros",
         "agreement_calls", "agreement_euros",
         "undetermined_calls", "undetermined_euros"),
        "array_position(ARRAY['ESTADO', 'AUTONOMICA', 'LOCAL', 'OTROS'], level1), level1"),
}

#: The columns that are the numerator of a share: `column -> (label, denominator)`. They print as
#: `label = n/d = %`. `v_metric_cpv` has none: codes overlap, so a share would invite adding rows to 100 %.
PAIRS = {
    "v_metric_grantor_concentration": {
        "top1_euros": ("top1", "euros"), "top3_euros": ("top3", "euros")},
    "v_metric_beneficiary_dependency": {
        "main_grantor_euros": ("main", "euros")},
    "v_metric_buyer_concentration": {"top1_euros": ("top1", "euros")},
    "v_metric_buyer_concentration_top3": {"top3_euros": ("top3", "euros")},
    "v_metric_awardee_dependency": {
        "main_buyer_euros": ("main", "euros")},
    # An SME lot has every awardee marked, a mixed one only some.
    "v_metric_sme": {
        "sme_contracts": ("sme", "contracts"),
        "sme_lots": ("sme_lots", "lots"),
        "sme_lots_euros": ("sme_euros", "euros"),
        "mixed_lots_euros": ("mixed", "euros")},
}

PRIORITIES_WARNING = (
    "WARNING: counting records is not counting euros, and a grant is not spending.\n"
    "Health and defence are funded through the budget and contracts, not through\n"
    "grants: a chart of priorities made from grants alone is wrong in a known\n"
    "direction, and has to say so wherever it is shown."
)

CPV_WARNING = (
    "WARNING: a notice with several CPV codes counts in each of them, so notices,\n"
    "lots and euros do not add up across rows. Within a row each lot counts once; the\n"
    "totals, once per lot, are in v_metric_procedure."
)

SME_WARNING = (
    "WARNING: sme counts the awards whose awardee carries the sentence «El adjudicatario es\n"
    "una PYME.» in the notice. BOE publishes no \"no\": without the mark the notice does not say it\n"
    "about that awardee, which does not mean it is not an SME. sme_lots and sme_euros are the\n"
    "lots with every awardee marked, and mixed those with some marked and others not."
)

#: The warning of each view that has one, printed between its header and its rows.
WARNING_NOTES = {
    "v_metric_composition": PRIORITIES_WARNING,
    "v_metric_cpv": CPV_WARNING,
    "v_metric_sme": SME_WARNING,
}

#: The figures of `v_coverage_pages` each view prints after those of `v_coverage`. A test requires every
#: figure of that view to be listed here.
OWN_COMPANIONS = {
    "v_metric_cpv": ("lot without a readable CPV",),
    "v_metric_sme": ("awardee without an SME mark",),
}

NOT_COMPUTABLE = (
    "not computable: purpose — the grants table has no such column;"
    " it will come when calls are ingested",
    "not computable: lots nobody won — the contracts table only keeps awarded lots;"
    " lots without an award and withdrawals are not stored",
)

#: Rows printed per view. The header gives the true count and a last line names the rest.
MAX_ROWS = 20


def companions_query(relation: str) -> str:
    """The rows without a window of `relation`, which is `v_coverage`, `v_coverage_pages` or the stored
    copy of one of them, never user input."""
    return (
        f"SELECT ledger, figure, numerator, denominator, population FROM {relation}"
        " WHERE day_window IS NULL ORDER BY ledger DESC, figure"
    )


COMPANIONS_QUERY = companions_query("v_coverage")

USAGE = (
    "usage: python -m boe_agent.commands.metrics [YYYY-MM [YYYY-MM]]"
    "   (no months: everything loaded; one: that month; two: from one to the other, both included)"
)

#: With a period the companion figures split in two: the rows marked with `PERIOD_MARKER`, and the undated.
PERIOD_NOTE = "(of the period)"
NO_DATE_NOTE = "(over everything loaded, they have no date)"


class Reading(NamedTuple):
    """Everything the report reads, from one snapshot. `in_period` holds the windowed rows that say
    what the data covers, limited to the period if there is one."""

    rows: dict[str, list[tuple]]
    companions: list[tuple]
    in_period: list[tuple]
    page_companions: list[tuple]


def _query(view_name: str, relation: str) -> str:
    """The query of `view_name` over `relation`: the view itself or the one that stores it."""
    columns, sort_order = COLUMNS[view_name]
    return f"SELECT ledger, {', '.join(columns)} FROM {relation} ORDER BY {sort_order}"


def _share(numerator, denominator) -> str:
    """`n/d = %`, or `-/d = no key` without a numerator.

    A buyer whose only awardee has a masked NIF has a NULL `top1_euros`: there is nobody to take a top
    share from, which is not 0 euros."""
    if numerator is None:
        return f"-/{denominator} = no key"
    share = Share(numerator, denominator, "")
    percentage = "no denominator" if share.percentage is None else f"{share.percentage:.3f}%"
    return f"{numerator}/{denominator} = {percentage}"


def _value(v) -> str:
    return "-" if v is None else str(v)


def _row(view_name: str, row: tuple) -> str:
    columns, _ = COLUMNS[view_name]
    field_values = dict(zip(columns, row[1:]))
    pairs = PAIRS.get(view_name, {})
    fragments = []
    for column_name in columns:
        if column_name in pairs:
            label, denominator = pairs[column_name]
            fragments.append(f"{label} = {_share(field_values[column_name], field_values[denominator])}")
        else:
            fragments.append(_value(field_values[column_name]))
    return "   " + " · ".join(fragments)


def _header_columns(view_name: str) -> str:
    columns, _ = COLUMNS[view_name]
    pairs = PAIRS.get(view_name, {})
    names = [
        f"{pairs[c][0]} = {c}/{pairs[c][1]}" if c in pairs else c for c in columns
    ]
    return "   " + " · ".join(names)


def _companion_line(row: tuple) -> str:
    _, figure, numerator, denominator, population = row
    return f"   {figure}: {_share(numerator, denominator)}  [{population}]"


def companion_lines(
    ledger: str, companions: list[tuple], *, with_period: bool = False
) -> list[str]:
    """The `companion figures [<ledger>]:` block: that ledger's rows, in their order.

    With `with_period` the rows carrying `PERIOD_MARKER` and the undated ones get separate headers. The
    argument, not the rows, picks the header, so an unmarked row is never read as part of the period."""
    in_ledger = [row for row in companions if row[0] == ledger]
    if not with_period:
        return [f"companion figures [{ledger}]:", *map(_companion_line, in_ledger)]
    in_period = [row for row in in_ledger if row[4].endswith(PERIOD_MARKER)]
    without_date = [row for row in in_ledger if not row[4].endswith(PERIOD_MARKER)]
    lines = [f"companion figures [{ledger}] {PERIOD_NOTE}:", *map(_companion_line, in_period)]
    if without_date:
        lines += [f"companion figures [{ledger}] {NO_DATE_NOTE}:", *map(_companion_line, without_date)]
    return lines


#: The classes in print order, direct first, with their names. "direct (title)" includes R6, which the title
#: only implies, so R5 and R6 are printed below it with their own pairs.
_ROUTE_LABELS = {
    "direct_award": "direct (title)",
    "competitive": "competitive",
    "agreement": "agreement",
    "undetermined": "undetermined",
}

#: The two sub-rows of the direct class, `(column prefix, name)`. Both are inside it and not added to it.
_DIRECT_SUBROWS = (
    ("r5", "of which R5, allocations fixed per recipient"),
    ("r6", "of which R6, one named recipient (inferred, not stated)"),
)


def _pair(numerator, denominator) -> str:
    """`n/d` with no percentage: the range prints none."""
    return f"{numerator}/{denominator}"


def _labellers(labels) -> tuple[str, ...]:
    """The distinct labellers of the labelled rows, sorted, so a person relabelling shows up."""
    return tuple(sorted({e.labeller for e in labels if e.labeller is not None}))


def _who_labelled(labellers: tuple[str, ...]) -> str:
    """Who labelled the rows, saying when a model did and no person reviewed it (a `claude-` labeller)."""
    text = f"labelled by {', '.join(labellers)}"
    from_model = [name.startswith("claude-") for name in labellers]
    if from_model and all(from_model):
        text += ", a model, not reviewed by a person"
    elif any(from_model):
        text += ", partly a model, not reviewed by a person"
    return text


def _enumerate_names(names: list[str]) -> str:
    """`A`, `A and B`, `A, B and C`."""
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


class Measure(NamedTuple):
    """The measured error of `VERSION` on a test set. The file has no award dates, so the month it
    covers travels with the measure."""

    month: str
    evaluations: tuple[Evaluation, ...]
    labellers: tuple[str, ...]


def _error_lines(measure: Measure) -> list[str]:
    """The measured error per stratum, with precision and recall of each class as pairs.

    The last line calls the direct figure a floor only when its precision is `n/n` overall. It is computed
    from the packaged file on each run, and two months are never added."""
    evaluations, labellers = measure.evaluations, measure.labellers
    by_stratum = {e.stratum: e for e in evaluations}
    everything = by_stratum["ALL"]
    lines = [
        f"   measured error of {VERSION} on the test set ({everything.rows} calls"
        f" from {measure.month} {_who_labelled(labellers)}; not the population above):"
    ]
    for e in evaluations:
        if not e.rows:
            lines.append(f"      {e.stratum}: 0 calls in the test set, no measured error")
            continue
        fragments = [
            f"{_ROUTE_LABELS[route_class]} precision"
            f" {_pair(e.precision[route_class].numerator, e.precision[route_class].denominator)}"
            f" · recall {_pair(e.recall[route_class].numerator, e.recall[route_class].denominator)}"
            for route_class in _ROUTE_LABELS
        ]
        lines.append(f"      {e.stratum} ({e.rows}): " + "; ".join(fragments))
    strata = [e for e in evaluations if e.stratum != "ALL"]
    scope = ""
    if any(not e.rows for e in strata):
        scope = " for " + _enumerate_names([e.stratum for e in strata if e.rows])
    direct = _ROUTE_LABELS["direct_award"]
    p = everything.precision["direct_award"]
    r = everything.recall["direct_award"]
    state = by_stratum["ESTADO"].recall["direct_award"]
    if p.denominator and p.numerator == p.denominator:
        lines.append(
            f"   {direct} is a floor{scope}: precision {_pair(p.numerator, p.denominator)}"
            f" (in the test, everything it marked as direct was direct) and recall"
            f" {_pair(r.numerator, r.denominator)} (in the test it missed the rest);"
            f" in ESTADO, recall {_pair(state.numerator, state.denominator)}"
        )
    else:
        lines.append(
            f"   {direct} is NOT a floor{scope}: precision {_pair(p.numerator, p.denominator)}"
            f" and recall {_pair(r.numerator, r.denominator)}; in ESTADO, recall"
            f" {_pair(state.numerator, state.denominator)}"
        )
    return lines


def _route_lines(rows: list[tuple], measures: tuple[Measure, ...]) -> list[str]:
    """The range of `v_metric_route` and each month's measured error below it.

    It is not printed if the view serves another version than the code, or the code is not the version the
    test sets measured: there would be no error to print with it. The header names the population, since
    calls without a classified route are only counted in the companion figures."""
    columns, _ = COLUMNS["v_metric_route"]
    versions = sorted({row[1] for row in rows})
    if versions != [VERSION]:
        return [
            f"   the view serves {', '.join(versions)} and the classifier in the code is {VERSION}:"
            " its measured error is not the view's, and the range is not printed without it"
        ]
    if VERSION != TEST_SET_VERSION:
        return [
            f"   the classifier in the code is {VERSION} and the packaged test set"
            f" measures {TEST_SET_VERSION}: a new version does not inherit that error (its test"
            " is that of other months), and the range is not printed without it"
        ]
    lines = [
        f"   award route by title ({VERSION}), per level1, over the calls with a classified"
        " route (the rest are in the companion figures): calls n/N"
        " · euros e/E, side by side; never a single share"
    ]
    for row in rows:
        v = dict(zip(columns, row[1:]))
        n, e = v["calls"], v["euros"]
        lines.append(f"   {v['level1']}: {n} calls · {e} €")
        for route_class in _ROUTE_LABELS:
            lines.append(
                f"      {_ROUTE_LABELS[route_class]}: {_pair(v[f'{route_class}_calls'], n)}"
                f" calls · {_pair(v[f'{route_class}_euros'], e)} €"
            )
            if route_class == "direct_award":
                for rule, name in _DIRECT_SUBROWS:
                    lines.append(
                        f"         {name}: {_pair(v[f'{rule}_calls'], n)}"
                        f" calls · {_pair(v[f'{rule}_euros'], e)} €"
                    )
    for measure in measures:
        lines.extend(_error_lines(measure))
    return lines


def lines_of_period(in_period: Sequence[tuple], period: Period | None) -> list[str]:
    """The `## period:` block: what was asked, `DATES_LINE` and what the data covers. It is printed
    without a period too, so the months of a report come from the data."""
    if period is None:
        return ["## period: everything loaded, no month filter", DATES_LINE,
                *period_lines(in_period)]
    return [f"## period: {period.caption()}", DATES_LINE,
            *period_lines(in_period, period.months())]


def report_lines(
    rows: dict[str, list[tuple]],
    companions: list[tuple],
    measures: tuple[Measure, ...],
    *,
    in_period: Sequence[tuple],
    page_companions: Sequence[tuple],
    period: Period | None = None,
) -> list[str]:
    """The lines of the report: the period block, then per view its header, warning, rows and companion
    figures, and at the end `NOT_COMPUTABLE`.

    `in_period` and `page_companions` have no default: without them the report would claim that no data
    was read, or lose two companion figures. The web prints these same lines."""
    lines: list[str] = lines_of_period(in_period, period)
    for view_name in VIEWS:
        view_rows = rows[view_name]
        ledgers = tuple(dict.fromkeys(row[0] for row in view_rows)) or LEDGERS[view_name]
        lines.append(f"## {view_name} [{', '.join(ledgers)}] ({len(view_rows)} rows)")
        if view_name in WARNING_NOTES:
            lines.append(WARNING_NOTES[view_name])
        if not view_rows:
            lines.append("(no rows)")
        elif view_name == "v_metric_route":
            lines.extend(_route_lines(view_rows, measures))
        else:
            lines.append(_header_columns(view_name))
            for row in view_rows[:MAX_ROWS]:
                lines.append(_row(view_name, row))
            if len(view_rows) > MAX_ROWS:
                lines.append(f"   … and {len(view_rows) - MAX_ROWS} more rows")
        own = OWN_COMPANIONS.get(view_name, ())
        from_view = [*companions, *(row for row in page_companions if row[1] in own)]
        for ledger in ledgers:
            lines.extend(companion_lines(ledger, from_view, with_period=period is not None))
    lines.extend(NOT_COMPUTABLE)
    return lines


def _inform(
    rows: dict[str, list[tuple]],
    companions: list[tuple],
    measures: tuple[Measure, ...],
    *,
    in_period: Sequence[tuple],
    page_companions: Sequence[tuple],
    period: Period | None = None,
) -> None:
    """Prints `report_lines` and then `COMMITMENTS_LABEL`, which the web already has on every page."""
    for line in report_lines(rows, companions, measures, in_period=in_period,
                             page_companions=page_companions, period=period):
        print(line)
    print(COMMITMENTS_LABEL)


class ImpossibleMeasure(Exception):
    """A test set that could not be loaded or measured. Not a `SystemExit`: `/metrics` shows it."""

    def __init__(self, file: str, cause: Exception):
        super().__init__(f"cannot measure the error of {VERSION} in {file}: {cause}")
        self.file = file
        self.cause = cause


def measure_it(month: str, file: str, load) -> Measure:
    """Loads a test set and measures `VERSION` on it. Raises `ImpossibleMeasure` naming the file."""
    try:
        test_set = load()
        return Measure(month, evaluate(test_set), _labellers(test_set))
    except (ValueError, FileNotFoundError, UnlabelledSet) as exc:
        raise ImpossibleMeasure(file, exc) from exc


def measures() -> tuple[Measure, Measure]:
    """The two measures the report prints, January and February."""
    return (
        measure_it("January 2025", "award_route_test.csv", load_test_set),
        measure_it("February 2025", "award_route_test_february.csv", load_february_test_set),
    )


#: The names of the three reads that are not one of `VIEWS`.
_COMPANIONS = "companions"
_OF_PERIOD = "period"
_PAGE_COMPANIONS = "page_companions"


def read_metrics(
    conn, period: Period | None = None, *, saved: bool = False
) -> Reading:
    """Every view of `VIEWS`, the companion figures and the period rows, in one read-only transaction.

    `saved` reads the `mv_` views, but only without a period: stored figures do not follow one. Raises
    `IncompleteSchema` if something is missing. Does not close `conn`. Transaction: opened and rolled back."""
    fixed = saved and period is None
    relation = {v: stored_name(v) if fixed else v for v in STORED_VIEWS}
    queries: dict = {view_name: (_query(view_name, relation[view_name]), None) for view_name in VIEWS}
    queries[_COMPANIONS] = (companions_query(relation["v_coverage"]), None)
    queries[_OF_PERIOD] = (
        period_query(relation["v_coverage"]), {"figures": list(PERIOD_FIGURES)})
    queries[_PAGE_COMPANIONS] = (companions_query(relation["v_coverage_pages"]), None)
    rows_read = read_several(
        conn, tables=STORED_REQUIRED_TABLES if fixed else REQUIRED_TABLES,
        queries=queries,
        adjustments=None if period is None else period.adjustments(),
    )
    return Reading(
        rows={view_name: rows_read[view_name] for view_name in VIEWS},
        companions=rows_read[_COMPANIONS],
        in_period=rows_read[_OF_PERIOD],
        page_companions=rows_read[_PAGE_COMPANIONS],
    )


def _main(argv: list[str] | None = None) -> None:
    """Prints the report of the `BOE_AGENT_DSN` database. Exits 2 on a bad period, an unusable test
    file or an incomplete schema. The test sets are measured before connecting: without their error
    there is no range to print. Transaction: rolled back."""
    try:
        period = read_period(sys.argv[1:] if argv is None else argv)
    except InvalidPeriod as exc:
        print(f"{exc}\n{USAGE}", file=sys.stderr)
        raise SystemExit(2) from exc
    try:
        error_measures = measures()
    except ImpossibleMeasure as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
    conn = connect_db()
    try:
        reading = read_metrics(conn, period)
    except IncompleteSchema as exc:
        print(f"cannot read the metrics: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()

    _inform(reading.rows, reading.companions, error_measures, in_period=reading.in_period,
            page_companions=reading.page_companions, period=period)


if __name__ == "__main__":
    from boe_agent.commands import event_log

    event_log.run_command("metrics", _main, usage=USAGE, arguments=sys.argv[1:])
