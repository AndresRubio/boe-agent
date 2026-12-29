"""`web/shape.py`: the shape of each line a command prints, and the invariant that no line is lost or
changed and its fragments join back into it.

Literal lines are written as the commands print them. The property tests take the lines from the commands'
own builders, over synthetic rows or over the seed of `tests/web/conftest.py` (marked `db`).
"""

import random
import re
from datetime import date
from decimal import Decimal

import pytest

from boe_agent.commands import search, coverage, dossier, metrics, delays
from boe_agent.db import dossier as db_dossier
from boe_agent.domain.route_classifier import VERSION
from boe_agent.domain.dossier_input import classify
from boe_agent.web.shape import NEUTRAL_LABELS, Block, Fragment, parse, ledger_of, all_lines
from tests.commands.test_delays import _january_with_twenty_two
from tests.web.conftest import split_up


def _one(line: str) -> Block:
    blocks = parse([line])
    assert len(blocks) == 1, blocks
    return blocks[0]


def _roles(line) -> list[tuple[str, str]]:
    return [(p.role, p.text) for p in line.fragments]


def _texts(line, role: str) -> list[str]:
    return [p.text for p in line.fragments if p.role == role]


def _check(lines: list[str]) -> list[Block]:
    """The invariant: every line, in order, and each one equal to its fragments joined."""
    blocks = parse(lines)
    assert all_lines(blocks) == split_up(lines)
    for block in blocks:
        for line in block.lines:
            assert "".join(p.text for p in line.fragments) == line.text, line
    return blocks


# --- one test per shape -------------------------------------------------------


@pytest.mark.parametrize("line, roles", (
    ("# nif:Q2866001G  Q2866001G CRUZ ROJA ESPAÑOLA  · kind nonprofit", [
        ("sep", "# "), ("key", "nif:Q2866001G"), ("sep", "  "),
        ("name", "Q2866001G CRUZ ROJA ESPAÑOLA"), ("sep", "  "), ("detail", "· kind nonprofit")]),
    ("# nif:A08435356  (no row in entities)", [
        ("sep", "# "), ("key", "nif:A08435356"), ("sep", "  "), ("name", "(no row in entities)")]),
))
def test_title(line, roles):
    b = _one(line)
    assert b.kind == "title"
    assert _roles(b.lines[0]) == roles


@pytest.mark.parametrize("line, title, detail", (
    ("## grants: 26 current · 2010449.44 aid_equivalent · 2025-01-02..2025-02-27",
     "grants", "26 current · 2010449.44 aid_equivalent · 2025-01-02..2025-02-27"),
    ("## v_metric_grantor_concentration [grants] (763 rows)",
     "v_metric_grantor_concentration", " [grants] (763 rows)"),
    ("## contracts: awardee_nif = A08435356 · 0 current",
     "contracts", "awardee_nif = A08435356 · 0 current"),
    ("## coverage", "coverage", None),
))
def test_section(line, title, detail):
    b = _one(line)
    assert b.kind == "section"
    fragments = dict(_roles(b.lines[0]))
    assert fragments["title"] == title
    assert fragments.get("detail") == detail


@pytest.mark.parametrize("line, pct", (
    ("grants/quarantine: 3/41178 = 0.007%  [grants]", 0.007),
    ("contracts/buyer without nif: 0/0 = no denominator  [contracts]", None),
    ("   top1 without awardee: -/76047.78 = no key  [euros]", None),
    ("   unclassified route: 12/1648 = 0.728%  [calls]", 0.728),
))
def test_measure(line, pct):
    b = _one(line)
    assert b.kind == "measure"
    assert b.extra["pct"] == pct


def test_measure_parts():
    b = _one("grants/windows of the month swept/2025-01: 31/31 = 100.000%  [days]")
    assert _roles(b.lines[0]) == [
        ("ledger", "grants/"), ("label", "windows of the month swept/2025-01"),
        ("sep", ": "), ("fraction", "31/31"), ("sep", " = "), ("pct", "100.000%"),
        ("sep", "  ["), ("population", "days"), ("sep", "]"),
    ]
    assert b.extra["ledger"] == "grants"
    assert ledger_of(b) == "grants"


def test_measure_without_ledger():
    b = _one("   no key: 4/26 = 15.385%  [grants]")
    assert b.extra["ledger"] is None and ledger_of(b) is None
    assert b.lines[0].level == 1


def test_ledger_of_a_coverage_line_that_is_not_a_measure():
    b = _one("contracts/something odd: no figure")
    assert b.kind == "text"
    assert ledger_of(b) == "contracts"


@pytest.mark.parametrize("line, sense", (
    # Periods: 100 % is everything looked at.
    ("grants/windows of the month swept/2025-01: 28/31 = 90.323%  [days]", "high_is_good"),
    ("contracts/summary completeness/2025-02: 28/31 = 90.323%  [days]", "high_is_good"),
    # Defects. Some share words with a neutral or a high-is-good label and must still alarm.
    ("grants/quarantine: 3/41178 = 0.007%  [grants]", "low_is_good"),
    ("   days in dead_letter: 0/59 = 0.000%  [days]", "low_is_good"),
    ("grants/quarantine with a current grant: 1/3 = 33.333%  [records]", "low_is_good"),
    ("grants/L0 windows not reflected in L1: 3/59 = 5.085%  [windows]", "low_is_good"),
    ("   L0 windows not reflected in L1: 3/59 = 5.085%  [windows]", "low_is_good"),
    ("contracts/L0 formalizations with neither contract nor quarantine: 2/1238 = 0.162%  [notices]",
     "low_is_good"),
    ("   money without a key: 305883832.99/2029756308.06 = 15.070%  [euros]", "low_is_good"),
    ("   lot without a procedure: 246/1541 = 15.964%  [current lots]", "low_is_good"),
    ("   lot without a readable CPV: 1/8 = 12.500%  [current lots]", "low_is_good"),
    # Neither: discards are normal ingestion, shared lots are how lots are made, and a missing SME
    # mark is a notice that does not say.
    ("grants/L0 discards: 3962781/4054597 = 97.736%  [records received from BDNS]", "neutral"),
    ("grants/L0 discards/2025-01-01: 2491/4076 = 61.114%  [records received from BDNS in the window]",
     "neutral"),
    ("   L0 discards: 3962781/4054597 = 97.736%  [records received from BDNS]", "neutral"),
    ("   money in shared lots: 705232174.00/2029756308.06 = 34.745%  [current awarded euros, once"
     " per lot (a shared lot with no key at all counts in money without a key)]", "neutral"),
    ("   lot with several awardees: 21/1541 = 1.363%  [current lots]", "neutral"),
    ("contracts/money in shared lots: 705232174.00/2029756308.06 = 34.745%  [euros]", "neutral"),
    ("contracts/lot with several awardees: 21/1541 = 1.363%  [current lots]", "neutral"),
    ("   awardee without an SME mark: 766/1648 = 46.481%  [current contracts]", "neutral"),
    ("   awards with an SME mark: 0/1 = 0.000%  [its current contracts]", "neutral"),
))
def test_the_direction_of_a_measure(line, sense):
    assert _one(line).extra["sense"] == sense


def test_the_share_of_a_cut_delays_table_is_neutral():
    """How many of the month's grants the printed rows hold says how much the table shows."""
    month, rows = _january_with_twenty_two()
    lines = delays.delay_lines(delays.Reading([month], rows, []))
    measures = [b for b in parse(lines) if b.kind == "measure"]
    assert len(measures) == 1
    assert measures[0].extra["sense"] == "neutral"
    assert str(delays.MAX_ROWS) in delays.SNAPSHOT_LABEL


def test_dossier_table_with_legend_header_rows_and_footer():
    lines = [
        "## grants: 26 current · 2010449.44 aid_equivalent · 2025-01-02..2025-02-27",
        "   by call (22 rows)",
        "   call_id · call_title · grants · aid_equivalent",
        "   812345 · GRANTS 2025: OPEN CALL · 3 · 1500.00",
        "   812346 · ANOTHER · 1 · -",
        "   … and 20 more rows",
        "   shared (1 rows)",
        "   document_id · lot · awardees · lot_amount",
        "   BOE-B-2025-1 · 2 · 3 · 900.00",
        "   lot_amount is the whole lot's, not this awardee's; it is not added to own_amount",
    ]
    blocks = _check(lines)
    assert [b.kind for b in blocks] == ["section", "table", "table", "text"]
    t = blocks[1]
    assert t.extra["legend"].text == lines[1]
    assert t.extra["header"].text == lines[2]
    assert [f.text for f in t.extra["rows"]] == lines[3:5]
    assert t.extra["footer"].text == lines[5]
    assert _texts(t.extra["header"], "column_name") == [
        "call_id", "call_title", "grants", "aid_equivalent"]
    # A `: ` inside a cell does not take the row out of its table.
    assert _texts(t.extra["rows"][0], "cell") == [
        "812345", "GRANTS 2025: OPEN CALL", "3", "1500.00"]
    assert set(_texts(t.extra["rows"][0], "sep")) == {" · "}
    assert [f.text for f in blocks[2].extra["rows"]] == [lines[8]]
    assert blocks[2].extra["footer"] is None


def test_metrics_table_without_legend():
    lines = [
        "## v_metric_grantor_concentration [grants] (2 rows)",
        "   grantor_id · grants · beneficiaries · euros · top1 = top1_euros/euros"
        " · top3 = top3_euros/euros · hhi",
        "   1234 · 10 · 4 · 28223.34 · top1 = 28223.34/28223.34 = 100.000%"
        " · top3 = 28223.34/28223.34 = 100.000% · 1.0000",
        "   5678 · 2 · 2 · 0.00 · top1 = -/0.00 = no key · top3 = 0.00/0.00 = no denominator · -",
        "companion figures [grants]:",
    ]
    blocks = _check(lines)
    assert [b.kind for b in blocks] == ["section", "table", "group"]
    t = blocks[1]
    assert t.extra["legend"] is None
    assert t.extra["header"].text == lines[1]
    cells = _texts(t.extra["rows"][0], "cell")
    assert cells[4] == "top1 = 28223.34/28223.34 = 100.000%"
    assert len(cells) == 7


def test_metrics_table_with_warning_between_section_and_header():
    lines = [
        "## v_metric_composition [grants, contracts] (1 rows)",
        metrics.PRIORITIES_WARNING,
        "   axis · value · rows · euros",
        "   entity_kind · nonprofit · 3 · 40.00",
    ]
    blocks = _check(lines)
    assert [b.kind for b in blocks] == ["section", "warning", "table"]
    assert len(blocks[1].lines) == 4
    assert blocks[2].extra["header"].text == lines[2]


@pytest.mark.parametrize("line", ("   (no rows)", "(no rows)"))
def test_empty_table(line):
    b = _one(line)
    assert b.kind == "table"
    assert b.extra["empty"] and b.extra["rows"] == () and b.extra["header"] is None


def test_table_without_header_the_dossier_candidates():
    lines = [
        '"cruz": 6 keys match; a dossier needs exactly one.',
        "   nif:Q2866001G · CRUZ ROJA ESPAÑOLA · grants 1 spellings, 3 times",
        "   nif:G28197564 · CRUZ BLANCA · grants 1 spellings, 1 times",
        "   … and 4 more",
        "ask again with the NIF: python -m boe_agent.commands.dossier <NIF>",
    ]
    blocks = _check(lines)
    assert [b.kind for b in blocks] == ["text", "table", "text"]
    t = blocks[1]
    assert t.extra["header"] is None
    assert len(t.extra["rows"]) == 2
    assert t.extra["footer"].text == lines[3]


def test_route_lines_are_not_a_table():
    """The award route and its measured error hold ` · `, but they are `label: …` sentences, so
    they come out as text with their level."""
    lines = [
        "## v_metric_route [grants] (1 rows)",
        "   award route by title (regex-v1), per level1, over the calls with a classified"
        " route (the rest are in the companion figures): calls n/N"
        " · euros e/E, side by side; never a single share",
        "   ESTADO: 12 calls · 3456.00 €",
        "      direct (title): 3/12 calls · 100.00/3456.00 €",
        "         of which R5, allocations fixed per recipient: 1/12 calls · 5/3456.00 €",
        "   measured error of regex-v1 on the test set (174 calls from January 2025"
        " labelled by claude-x; not the population above):",
        "      ESTADO (40): direct (title) precision 3/3 · recall 3/5;"
        " agreement precision 1/1 · recall 1/1",
        "      LOCAL: 0 calls in the test set, no measured error",
    ]
    blocks = _check(lines)
    assert [b.kind for b in blocks] == ["section"] + ["text"] * 7
    assert [b.lines[0].level for b in blocks[1:]] == [1, 1, 2, 3, 1, 2, 2]


def test_group():
    blocks = _check([
        "entities:", "companion figures [grants]:", "period swept [grants]:",
        "grantors: (none)", "companion figures:",
    ])
    assert [b.kind for b in blocks] == ["group"] * 5
    assert [b.extra["empty"] for b in blocks] == [False, False, False, True, False]
    assert _roles(blocks[1].lines[0]) == [
        ("title", "companion figures"), ("sep", " ["), ("ledger", "grants"), ("sep", "]"),
        ("sep", ":")]


def test_the_period_block_and_the_companions_with_period():
    """A period is a section with its detail. Its companion figures are still a group of their
    ledger, what they add in brackets is a note, and a month without data is text of its ledger."""
    lines = [
        "## period: 2024-11..2025-02 (4 months requested)",
        metrics.DATES_LINE,
        "period swept [grants]:",
        "grants/windows of the month swept/2024-11..2024-12 (2 months):"
        " no swept window; these are not zeros, the data has not been looked at",
        "grants/windows of the month swept/2025-01: 31/31 = 100.000%"
        "  [days of the award month]",
        "grants/windows of the month swept/2025-02: no swept window;"
        " these are not zeros, the data has not been looked at",
        "period observed [contracts]: 1 windows with a summary, 2025-01-02..2025-01-02",
        "contracts/summary completeness/2024-11..2024-12 (2 months):"
        " no window with a summary; these are not zeros, the data has not been looked at",
        "contracts/summary completeness/2025-02: no window with a summary;"
        " these are not zeros, the data has not been looked at",
        "## v_metric_month_end [grants] (0 rows)",
        "(no rows)",
        "companion figures [grants] (of the period):",
        "   unattributed grants: 1/2 = 50.000%  [p, in the period]",
        "companion figures [grants] (over everything loaded, they have no date):",
        "   beneficiary without an entity kind: 1/2 = 50.000%  [entities with a NIF]",
    ]
    blocks = _check(lines)
    assert [b.kind for b in blocks] == [
        "section", "text", "group", "text", "measure", "text", "text", "text", "text",
        "section", "table", "group", "measure", "group", "measure"]
    assert _roles(blocks[0].lines[0]) == [
        ("sep", "## "), ("title", "period"), ("sep", ": "),
        ("detail", "2024-11..2025-02 (4 months requested)")]
    assert [ledger_of(b) for b in blocks[3:9]] == [
        "grants", "grants", "grants", None, "contracts", "contracts"]
    for block, note in ((blocks[11], "(of the period)"),
                        (blocks[13], "(over everything loaded, they have no date)")):
        assert _roles(block.lines[0]) == [
            ("title", "companion figures"), ("sep", " ["), ("ledger", "grants"), ("sep", "]"),
            ("sep", " "), ("note", note), ("sep", ":")]
        assert not block.extra["empty"]


def test_list_of_each_search_corpus():
    lines = [
        "entities:",
        "  nif:Q2866001G  Q2866001G CRUZ ROJA ESPAÑOLA  (3/26)",
        "  idp:7777001  ZZZQUIROGA WITHOUT NIF  (1/1)",
        "grantors:",
        "  E04990101  ESTADO / MINISTERIO DE SANIDAD / -  (2)",
        "buyers:",
        "  Q2826000H  (1)",
        "calls:",
        "  812345  GRANTS · 2025 FOR CRUZ ROJA  (4)",
        "awardees:",
        "  nif:A08435356  TEST COMPANY SA  (1/2)",
        "  —  PERSON WITHOUT NIF  BOE-B-2025-9001 lot 2  no dossier: no NIF",
        "  —  ANOTHER PERSON  ****5678*  BOE-B-2025-9002  no dossier: masked NIF",
    ]
    blocks = _check(lines)
    assert [b.kind for b in blocks] == ["group", "listing"] * 5
    assert len(blocks[1].lines) == 2 and len(blocks[9].lines) == 3
    assert all(ln.level == 1 for b in blocks[1::2] for ln in b.lines)
    assert _roles(blocks[1].lines[0]) == [
        ("indentation", "  "), ("key", "nif:Q2866001G"), ("sep", "  "),
        ("name", "Q2866001G CRUZ ROJA ESPAÑOLA"), ("sep", "  "), ("tally", "(3/26)")]
    assert _roles(blocks[5].lines[0]) == [
        ("indentation", "  "), ("key", "Q2826000H"), ("sep", "  "), ("tally", "(1)")]
    # A ` · ` in the name does not turn a row of `search` into a table.
    assert dict(_roles(blocks[7].lines[0]))["name"] == "GRANTS · 2025 FOR CRUZ ROJA"
    assert _roles(blocks[9].lines[2]) == [
        ("indentation", "  "), ("key", "—"), ("sep", "  "), ("name", "ANOTHER PERSON"),
        ("sep", "  "), ("datum", "****5678*"), ("sep", "  "), ("datum", "BOE-B-2025-9002"),
        ("sep", "  "), ("note", "no dossier: masked NIF")]


@pytest.mark.parametrize("query, counters", (
    ('"cruz roja"', ["1 entities", "0 grantors", "2 buyers", "0 calls", "1 awardees"]),
    ('"a": b · "c"', ["0 entities", "0 grantors", "0 buyers", "0 calls", "0 awardees"]),
))
def test_summary(query, counters):
    b = _one(f"{query}: {' · '.join(counters)}")
    assert b.kind == "summary"
    assert b.lines[0].fragments[0].text == query
    assert _texts(b.lines[0], "counter") == counters


def test_multi_line_warning():
    blocks = _check([dossier.WARNING_NOTE])
    assert [b.kind for b in blocks] == ["warning"]
    assert len(blocks[0].lines) == 3
    assert blocks[0].lines[0].fragments[0] == Fragment("WARNING: ", "label")


def test_the_warning_ends_at_the_next_shape():
    blocks = _check([metrics.PRIORITIES_WARNING, "(no rows)", "something else"])
    assert [b.kind for b in blocks] == ["warning", "table", "text"]
    blocks = _check(["WARNING: one", "two", "", "three"])
    assert [b.kind for b in blocks] == ["warning", "empty", "text"]
    assert len(blocks[0].lines) == 2


def test_delays_row():
    b = _one("2025-01: 41178 grants, delay min 0 · p50 54 · p90 103 · max 391 days;"
             " horizon 270 days [31/31 swept windows] · p90 CENSORED")
    assert b.kind == "row"
    assert b.lines[0].fragments[0].text == "2025-01"
    assert _texts(b.lines[0], "datum")[1:4] == [
        "p50 54", "p90 103", "max 391 days; horizon 270 days [31/31 swept windows]"]


def test_blank_lines():
    blocks = _check(["   by notice (1 rows)", "   document_id · lot", "   B · 1", "", "   B · 2"])
    assert [b.kind for b in blocks] == ["table", "empty", "table"]
    assert blocks[1].lines[0].text == ""
    assert blocks[2].extra["header"] is None  # the blank line closed the first table


@pytest.mark.parametrize("line", (
    "not computable: purpose — the grants table has no such column",
    "no ledger has rows for nif:Q2866001G",
    "#no space",
    "something: 3/4 = a lot",
))
def test_text_fallback(line):
    assert _one(line).kind == "text"


def test_indent_and_level():
    blocks = _check(["no indent", "   three", "      six", "         nine", "  two"])
    assert [b.lines[0].level for b in blocks] == [0, 1, 2, 3, 1]
    assert blocks[1].lines[0].fragments[0].text == "   "


def test_a_line_with_a_newline_is_split_first():
    blocks = _check(["# a  b\n## c: d"])
    assert [b.kind for b in blocks] == ["title", "section"]


# --- the invariant, over the lines the commands print ------------------------


def _metrics_rows() -> dict[str, list[tuple]]:
    """Synthetic rows for every view, with more than `MAX_ROWS` in one, `None` numerators (`no key`)
    and zero denominators."""
    rows: dict[str, list[tuple]] = {}
    for view_name, (columns, _) in metrics.COLUMNS.items():
        ledger = metrics.LEDGERS[view_name][0]
        n = 23 if view_name == "v_metric_grantor_concentration" else 2
        view_rows = []
        for i in range(n):
            field_values: list[object] = []
            for c in columns:
                if c == "version":
                    field_values.append(VERSION)
                elif c == "level1":
                    field_values.append(("ESTADO", "LOCAL")[i % 2])
                elif c in ("top1_euros", "top3_euros") and i == 1:
                    field_values.append(None)
                elif c == "euros" and i == 2:
                    field_values.append(Decimal("0.00"))
                else:
                    field_values.append(Decimal(f"{i + 1}.50") if c.startswith("euros") else i + 1)
            view_rows.append((ledger, *field_values))
        rows[view_name] = view_rows
    rows["v_metric_month_end"] = []
    return rows


_COMPANIONS = [
    ("grants", "quarantine", 3, 41178, "grants"),
    ("grants", "money without a key", None, 26, "grants"),
    ("contracts", "buyer without nif", 0, 0, "contracts"),
]

_COVERAGE = [
    ("grants", "quarantine", None, 3, 41178, "grants"),
    ("grants", "windows of the month swept", "2025-01", 31, 31, "days"),
    ("contracts", "summary completeness", "2025-02", 0, 0, "days"),
]

#: As `v_coverage` gives them with a period: the rows that followed it carry the mark in their
#: population.
_FLAGGED_COMPANIONS = [
    ("grants", "quarantine", 3, 41178, "grants, in the period"),
    ("grants", "beneficiary without an entity kind", 1, 2, "entities"),
    ("contracts", "buyer without nif", 0, 0, "contracts, in the period"),
    ("contracts", "notice without a date", 0, 5, "contracts"),
]


def _dossier(*, contracts, empty_grants=False) -> db_dossier.Dossier:
    by_call = tuple(
        (800000 + i, f"CALL {i}: GRANTS · {'X' * 120}", i, Decimal(i)) for i in range(22))
    grants = (
        db_dossier.GrantBlock(0, Decimal(0), None, None, (), ()) if empty_grants
        else db_dossier.GrantBlock(
            26, Decimal("2010449.44"), date(2025, 1, 2), date(2025, 2, 27),
            (("ESTADO", "MINISTERIO DE SANIDAD", None, 3, Decimal("10.00")),), by_call))
    return db_dossier.Dossier(
        header=db_dossier.Header("nif:Q2866001G", "CRUZ ROJA ESPAÑOLA", "nonprofit"),
        grant_spellings=(("CRUZ ROJA ESPAÑOLA", 3), ("CRUZ ROJA", 1)),
        boe_spellings=(),
        grants=grants,
        contracts=contracts,
        companions=tuple(_COVERAGE[:1]),
        period=tuple(_COVERAGE[1:]),
    )


#: The two figures of `v_coverage_pages`, one of the period and one not.
_PAGE_COMPANIONS = [
    ("contracts", "awardee without an SME mark", 766, 1648, "current contracts"),
    ("contracts", "lot without a readable CPV", 0, 5, "current lots, in the period"),
]


def _synthetic_pages() -> dict[str, list[str]]:
    contracts = db_dossier.ContractBlock(
        "Q2866001G", 3, Decimal("900.00"), 2,
        (("Q2826000H", "BUYER BODY", 3, Decimal("900.00")),),
        (("BOE-B-2025-1", 1, Decimal("900.00")),),
        (("BOE-B-2025-2", 2, 3, Decimal("5000.00")),),
        by_cpv=((None, None, 1, 1),),
        with_sme_flag=1,
        flag_per_award=(("BOE-B-2025-1", 1, True), ("BOE-B-2025-2", 2, False)))
    results: dict[str, list[tuple]] = {
        "entities": [("nif:Q2866001G", "Q2866001G", "CRUZ ROJA", 3, 26)] * 22,
        "grantors": [],
        "buyers": [("Q2826000H", 1)],
        "calls": [(812345, "GRANTS · 2025", 4)],
        "awardees": [
            ("nif:A08435356", "A08435356", "COMPANY", 1, 2, True, None, None),
            (None, None, "PERSON", None, 1, False, "BOE-B-2025-9001", 2),
            (None, "****5678*", "ANOTHER", None, 1, False, "BOE-B-2025-9002", None),
        ],
    }
    candidates = db_dossier.Candidates(
        rows=(("nif:Q2866001G", "CRUZ ROJA", 1, 3, None, None),
              ("nif:A08435356", "COMPANY", None, None, 1, 2)),
        total=5, without_dossier=2)
    return {
        "coverage": coverage.lines(_COVERAGE),
        "metrics": metrics.report_lines(
            _metrics_rows(), _COMPANIONS, metrics.measures(), in_period=_COVERAGE[1:],
            page_companions=_PAGE_COMPANIONS),
        "metrics_with_period": metrics.report_lines(
            _metrics_rows(), _FLAGGED_COMPANIONS, metrics.measures(),
            in_period=_COVERAGE[1:], page_companions=_PAGE_COMPANIONS,
            period=metrics.read_period(["2025-01", "2025-03"])),
        "coverage_with_period": coverage.coverage_lines(
            _COVERAGE, metrics.read_period(["2025-01"])),
        "companions": metrics.companion_lines("grants", _COMPANIONS),
        "delays": delays.delay_lines(delays.Reading(
            [
                ("2025-01", 41178, 0, 54, 103, 391, 31, 31, 270, True),
                ("2025-02", 100, 0, 1, 2, 3, 0, 28, None, False),
            ],
            # A cut section (22 grantors in January) and one without rows.
            [("2025-01", 100 + i, "local", f"town council {i}", None, 22 - i, 0, 5, 40, 90,
              270, i == 0) for i in range(22)],
            _COMPANIONS,
        )),
        "search": search.search_lines('cruz "roja" · x', results),
        "dossier": dossier.dossier_lines(
            _dossier(contracts=contracts), no_dossier_warning="2 more match"),
        "dossier_not_applicable": dossier.dossier_lines(
            _dossier(contracts=db_dossier.NotApplicable(), empty_grants=True)),
        "candidates": dossier.candidate_lines("cruz", candidates),
    }


@pytest.mark.parametrize("page", sorted(_synthetic_pages()))
def test_no_line_is_lost_in_the_command_lines(page):
    _check(_synthetic_pages()[page])


@pytest.mark.parametrize("kind, role, pattern", (
    ("title", "key", r"nif:Q2866001G"),
    ("section", "title", r"coverage"),
    ("measure", "pct", r"\d+\.\d{3}%"),
    ("measure", "pct", r"no denominator"),
    ("measure", "pct", r"no key"),
    ("measure", "ledger", r"contracts/"),
    ("table", "column_name", r"top1 = top1_euros/euros"),
    ("table", "tally", r" \(\d+ rows\)"),
    ("table", "note", r"… and \d+ more rows"),
    ("table", "note", r"… and \d+ more"),
    ("table", "note", r"\(no rows\)"),
    ("group", "ledger", r"grants"),
    ("group", "note", r"\(of the period\)"),
    ("group", "note", r"\(over everything loaded, they have no date\)"),
    ("group", "note", r"\(none\)"),
    ("listing", "note", r"no dossier: no NIF"),
    ("listing", "note", r"no dossier: masked NIF"),
    ("summary", "counter", r"\d+ awardees"),
    ("warning", "label", r"WARNING: "),
    ("row", "datum", r"p50 \d+"),
    ("text", "text", r"dates: .+"),
))
def test_every_pattern_still_meets_a_line_a_command_prints(kind, role, pattern):
    """A pattern that drifts from its command fails silently, as plain text: each one, and each of
    its alternatives, has to recognise something the builders print."""
    assert any(
        p.role == role and re.fullmatch(pattern, p.text)
        for lines in _synthetic_pages().values()
        for block in parse(lines) if block.kind == kind
        for line in block.lines for p in line.fragments)


def test_the_synthetic_metrics_tables_have_header_and_footer():
    blocks = parse(_synthetic_pages()["metrics"])
    tables = [b for b in blocks if b.kind == "table" and not b.extra["empty"]]
    assert tables and all(t.extra["header"] is not None for t in tables)
    assert any(t.extra["footer"] is not None for t in tables)


def test_no_line_is_lost_with_random_lines():
    """Random lines made of the pieces the rules look at: the shape may be any, but no line is
    lost or changed."""
    chunks = ["# ", "## ", "   ", "  ", " · ", ": ", "/", " = ", "%", "  [", "]", "(", ")",
              "no rows", "no key", "no denominator", "WARNING: ", "… and 3 more rows",
              " (4 rows)", "(none)", "2025-01", " p50 ", '"', "nif:Q2866001G",
              "grants/", "contracts/", "12.500", "abc", "\n", " ", "axis", "_"]
    rng = random.Random(20261007)
    for _ in range(300):
        lines = ["".join(rng.choice(chunks) for _ in range(rng.randint(0, 8)))
                 for _ in range(rng.randint(1, 12))]
        _check(lines)


# --- the invariant, over the seeded database ----------------------------------


@pytest.mark.db
def test_no_line_is_lost_in_the_seed_pages(demo):
    conn = demo["admin"]
    pages = {
        "coverage": coverage.lines(coverage.read_coverage(conn)),
        "delays": delays.delay_lines(delays.read_delays(conn)),
    }
    read_row = metrics.read_metrics(conn)
    pages["metrics"] = metrics.report_lines(
        read_row.rows, read_row.companions, metrics.measures(), in_period=read_row.in_period,
        page_companions=read_row.page_companions)
    for ledger in ("grants", "contracts"):
        pages[f"companions {ledger}"] = metrics.companion_lines(ledger, read_row.companions)
    for q in ("prueba", "cruz", "persona", "nobody at all"):
        pages[f"search {q}"] = search.search_lines(q, search.read_search(conn, q))
    for q in ("A08435356", "Q2866001G", "cruz", "nobody at all"):
        resolution = db_dossier.resolve(conn, classify(q))
        read_row = None
        if isinstance(resolution, db_dossier.UniqueKey):
            read_row = db_dossier.read_dossier(conn, resolution.key, tables=dossier.REQUIRED_TABLES)
        pages[f"dossier {q}"], _ = dossier.output_lines(q, resolution, read_row)
    for name, lines in pages.items():
        assert lines, name
        _check(lines)
    kinds = {b.kind for lines in pages.values() for b in parse(lines)}
    assert kinds >= {"title", "section", "measure", "table", "group", "listing", "summary",
                     "warning", "text"}


@pytest.mark.db
def test_the_neutral_labels_are_figures_the_database_serves(demo):
    """A renamed figure would get an alarm colour with no other test failing."""
    reading = metrics.read_metrics(demo["admin"])
    figures = [row[1] for row in (*reading.companions, *reading.page_companions)]
    for label in NEUTRAL_LABELS:
        if label != delays.SNAPSHOT_LABEL:
            assert any(label in figure for figure in figures), label
