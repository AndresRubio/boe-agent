"""No SQL of the code, the migrations, the chat's CSVs or `deploy/` aggregates a grant's face
value: `face_amount` as a column, `importe` in a raw record. The chat's CSVs never add up
`award_amount` either. Why: docs/sources/bdns.md#what-a-record-holds.

It searches text and does not parse SQL, so it misses a column alias from a CTE or a
subquery, an aggregate not in `AGGREGATES` (`count` adds no money) and SQL built in a
string.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# Each aggregate's argument is read up to its closing parenthesis, so a face value in DISTINCT,
# coalesce or CASE is seen and one in a FILTER outside is not. Ordered set aggregates also get their
# `WITHIN GROUP` read. `total` is no SQL aggregate and would only add false positives.
AGGREGATES = ("sum", "avg", "min", "max", "stddev", "stddev_pop", "stddev_samp", "variance",
              "var_pop", "var_samp", "array_agg", "jsonb_agg", "json_agg", "percentile_cont",
              "percentile_disc", "mode")
AGGREGATE_START = re.compile(
    rf'(?<![\w"])"?(?:{"|".join(AGGREGATES)})(?!\w)"?\s*\(', re.IGNORECASE)
INSIDE_THE_GROUP = re.compile(r"\s*WITHIN\s+GROUP\s*\(", re.IGNORECASE)
BARE_FACE_AMOUNT = re.compile(r"(?<!\w)(?:face_amount|importe)(?!\w)", re.IGNORECASE)
#: Only for the chat's CSVs: contract money is added per lot (`lot_amount` where
#: `represents_lot`) or per awardee (`own_amount`).
BARE_AWARD_AMOUNT = re.compile(r"(?<!\w)award_amount(?!\w)", re.IGNORECASE)


def _argument(text: str, opens: int) -> tuple[str, int]:
    """What lies between `text[opens]` and its closing parenthesis, and the position after
    it; to the end of `text` when it is not closed."""
    depth = 0
    for i in range(opens, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[opens + 1:i], i + 1
    return text[opens + 1:], len(text)


def _face_amount_aggregates(text: str, *, with_award_amount: bool = False) -> list[str]:
    """Each aggregate of `text` over a face value, as `name(argument)`, and with
    `with_award_amount` also those over `award_amount`."""
    patterns = [BARE_FACE_AMOUNT]
    if with_award_amount:
        patterns.append(BARE_AWARD_AMOUNT)
    found = []
    for start in AGGREGATE_START.finditer(text):
        argument, end_at = _argument(text, start.end() - 1)
        within = INSIDE_THE_GROUP.match(text, end_at)
        if within:
            ordering, _ = _argument(text, within.end() - 1)
            argument = f"{argument}) WITHIN GROUP ({ordering}"
        if any(p.search(argument) for p in patterns):
            found.append(f"{start.group(0)}{argument})")
    return found


class TestTheScannerItself:
    """The repository scan passes when nothing matches, so the scanner is proved on its own."""

    @pytest.mark.parametrize("fragment", [
        "SUM(importe)",
        "sum( face_amount )",
        "SUM(c.importe)",
        "AVG(grants.importe)",
        "Sum(Importe)",
        "sum(IMPORTE)",
        "MIN(importe)",
        "MAX(importe)",
        "SUM(\n    importe\n)",
        "sum(\n  grants.face_amount\n)",
        "SELECT SUM(face_amount) FROM grants",
        "sum(partial->>'importe')",
        "sum(partial ->> 'importe')",
        "SUM((partial->>'importe')::numeric)",
        "SUM((partial ->> 'importe')::numeric)",
        "avg(partial->'importe')",
        "avg(partial -> 'importe')",
        "MAX((partial->'importe')::numeric)",
        "MIN((partial -> 'importe')::numeric)",
        "sum(DISTINCT face_amount)",
        "sum(coalesce(face_amount,0))",
        "sum(CASE WHEN x THEN face_amount END)",
        "avg(nullif(importe,0))",
        "sum(round(face_amount,2))",
        "SUM(c.aid_equivalent + coalesce(c.face_amount, 0))",
        "max(coalesce((partial->>'importe')::numeric, 0))",
        "SUM (importe)",
        "sum\n(importe)",
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY face_amount)",
        "percentile_disc(0.9) within group (order by c.importe desc)",
        "mode() WITHIN GROUP (ORDER BY face_amount)",
        "stddev(importe)",
        "stddev_pop(importe)",
        "stddev_samp(importe)",
        "variance(importe)",
        "var_pop(importe)",
        "var_samp(importe)",
        "array_agg(importe)",
        "jsonb_agg(importe)",
        "json_agg(importe)",
        '"sum"(importe)',
        '"SUM" (importe)',
        "pg_catalog.sum(face_amount)",
        "sum(face_amount) OVER (PARTITION BY level1)",
    ])
    def test_detects_aggregates_over_a_face_amount(self, fragment):
        assert _face_amount_aggregates(fragment)

    @pytest.mark.parametrize("fragment", [
        "aid_exceeds_face_amount",
        "importe_total",
        "SELECT face_amount",
        "sum(aid_equivalent)",
        "SUM(aid_exceeds_face_amount)",
        "SUM(importe_total)",
        "SELECT face_amount FROM grants",
        "avg(aid_equivalent), sum(selected_bid_value)",
        "SELECT partial->>'importe' FROM quarantine",
        "partial->>'importe'",
        "avg(partial->>'aid_equivalent')",
        "sum(partial->>'importe_total')",
        "sum(x) FILTER (WHERE face_amount > 0)",
        "sum(aid_exceeds_face_amount::int)",
        "sum(award_amount)",
        "sum(a.lot_amount) FILTER (WHERE a.represents_lot)",
        "max(buyer.current_award_amount)",
        "sum(x) + face_amount",
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY aid_equivalent)",
        "mode() WITHIN GROUP (ORDER BY lot_amount)",
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY x) FILTER (WHERE face_amount > 0)",
        "array_agg(aid_exceeds_face_amount)",
        "summary(importe)",
        "maximum(importe)",
        "count(face_amount)",
    ])
    def test_does_not_flag_what_does_not_aggregate_a_face_amount(self, fragment):
        assert not _face_amount_aggregates(fragment)

    @pytest.mark.parametrize("fragment", [
        "sum(award_amount)",
        "SUM(a.award_amount)",
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY award_amount)",
        "sum(DISTINCT v_award.award_amount)",
        "avg(coalesce(award_amount, 0))",
        "sum(face_amount)",
    ])
    def test_in_csvs_also_detects_award_amount(self, fragment):
        # Adding award_amount counts a lot once per awardee. Frozen migrations do it in
        # views since replaced, so only the CSVs are held to it.
        assert _face_amount_aggregates(fragment, with_award_amount=True)

    @pytest.mark.parametrize("fragment", [
        "sum(current_award_amount)",
        "SELECT award_amount FROM v_award",
        "sum(lot_amount) FILTER (WHERE award_amount > 0)",
    ])
    def test_in_csvs_leaves_what_does_not_add_award_amount(self, fragment):
        assert not _face_amount_aggregates(fragment, with_award_amount=True)

    def test_outside_csvs_award_amount_does_not_count(self):
        assert not _face_amount_aggregates("sum(award_amount)")


#: The CSVs holding SQL the chat's model copies: prompt examples and evaluator references.
CSV_WITH_SQL = (
    ROOT / "src" / "boe_agent" / "data" / "prompt_examples.csv",
    ROOT / "src" / "boe_agent" / "data" / "demo_questions.csv",
)


def _files_to_scan() -> list[Path]:
    """The Python and CSVs of `src/`, the migrations and the SQL of `deploy/`."""
    return [*(ROOT / "src").rglob("*.py"), *(ROOT / "migrations").glob("*.sql"),
            *(ROOT / "src" / "boe_agent" / "data").glob("*.csv"), *(ROOT / "deploy").glob("*.sql")]


def _infractions_of(file: Path, text: str) -> list[str]:
    """The forbidden aggregates of `text`, read from `file`."""
    return _face_amount_aggregates(text, with_award_amount=file in CSV_WITH_SQL)


class TestNoAggregateInTheRepository:
    def test_the_scope_reaches_the_csvs_and_deploy(self):
        files = {f.relative_to(ROOT).as_posix() for f in _files_to_scan()}
        for expected in ("src/boe_agent/data/prompt_examples.csv",
                         "src/boe_agent/data/demo_questions.csv",
                         "deploy/demo_roles.sql",
                         "src/boe_agent/chat/instructions.py",
                         "migrations/0001_migracion.sql"):
            assert expected in files, expected
        assert {f.relative_to(ROOT).as_posix() for f in CSV_WITH_SQL} == {
            "src/boe_agent/data/prompt_examples.csv", "src/boe_agent/data/demo_questions.csv"}

    def test_award_amount_counts_in_sql_csvs_and_not_elsewhere(self):
        for file in CSV_WITH_SQL:
            assert _infractions_of(file, "sum(award_amount)"), file
        # Outside the CSVs it does not count.
        assert not _infractions_of(ROOT / "migrations" / "0014_vistas.sql",
                                   "sum(award_amount)")

    def test_no_file_aggregates_over_face_amount(self):
        files = _files_to_scan()
        assert files, "found no file to scan, so the paths are wrong"

        infractions = {}
        for file in files:
            matches = _infractions_of(file, file.read_text(encoding="utf-8"))
            if matches:
                infractions[str(file.relative_to(ROOT))] = matches

        assert infractions == {}
