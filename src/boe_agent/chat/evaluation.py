"""Scoring a model on the demo questions.

It loads the questions, normalizes SQL so that a test can check no question repeats the
template of a prompt example, and compares the rows of a response with the reference's. A
question may also carry a forbidden query (`forbidden_sql`): a column of the response equal
to one of its columns fails it, which is how adding up the two ledgers counts as wrong even
when both figures are also given.

`ledgers_in_one_column` only reports: the `UNION` rule also flags unions that mix nothing.
"""

import csv
import io
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from importlib import resources
from pathlib import Path

from boe_agent.chat import sql_review
from boe_agent.chat.flow import Response

_DATA_PACKAGE = "boe_agent.data"
_NAME = "demo_questions.csv"
_COLUMNS = ["id", "split", "question", "reference_sql", "ordered", "decimals", "notes",
            "forbidden_sql"]
#: The `unseen*` splits were each written without sight of the prompt and are scored once.
SPLITS = ("development", "held_out", "unseen", "unseen2", "unseen3", "unseen4",
          "unseen5", "unseen6")


@dataclass(frozen=True)
class Question:
    id: str
    split: str
    question: str
    reference_sql: str | None
    ordered: bool
    decimals: int
    notes: str
    forbidden_sql: str | None = None


def load_questions(*, path: Path | None = None) -> tuple[Question, ...]:
    """The rows of `demo_questions.csv`. Raises `ValueError` if a column or value is not of the
    expected shape."""
    text = (path.read_text(encoding="utf-8") if path is not None else
            resources.files(_DATA_PACKAGE).joinpath(_NAME).read_text(encoding="utf-8"))
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames != _COLUMNS:
        raise ValueError(f"{_NAME}: columns {reader.fieldnames}")
    questions = []
    for f in reader:
        if f["split"] not in SPLITS or f["ordered"] not in ("yes", "no"):
            raise ValueError(f"{_NAME}: {f['id']}: unknown split or ordered value")
        reference = f["reference_sql"].strip() or None
        forbidden = f["forbidden_sql"].strip() or None
        if forbidden is not None and reference is None:
            raise ValueError(f"{_NAME}: {f['id']}: a question without a reference has no"
                             " forbidden query")
        questions.append(Question(f["id"], f["split"], f["question"].strip(), reference,
                                  f["ordered"] == "yes", int(f["decimals"]), f["notes"].strip(),
                                  forbidden))
    return tuple(questions)


_LITERAL = re.compile(r"'(?:[^']|'')*'")
_NUMBER = re.compile(r"\b\d+(?:\.\d+)?\b")
_ALIAS = re.compile(r'\bas\s+(?:"[^"]*"|\w+)')


def normalize_sql(sql: str) -> str:
    """`sql` in lower case with each text literal, number and `as` alias replaced by `?` and
    spaces joined: the template. Without aliases, or renaming one would pass a question off as
    different from an example."""
    text = _NUMBER.sub("?", _LITERAL.sub("?", sql.lower()))
    text = _ALIAS.sub("as ?", text)
    return " ".join(text.split())


def _normalized(value, decimals: int):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)):
        try:
            return Decimal(str(value)).quantize(Decimal(1).scaleb(-decimals))
        except InvalidOperation:
            # Infinity, NaN or over 28 digits: not quantized, compared as is.
            return value
    if isinstance(value, datetime) and value.time() == datetime.min.time():
        return value.date()
    if isinstance(value, str):
        # BDNS writes some names with non-breaking spaces, which nobody can see.
        return value.replace("\N{NO-BREAK SPACE}", " ")
    if isinstance(value, date):
        return value
    return str(value)


def _assignments(compatible: list[list[int]], used=()):
    if not compatible:
        yield ()
        return
    for j in compatible[0]:
        if j not in used:
            for rest in _assignments(compatible[1:], (*used, j)):
                yield (j, *rest)


def matches(reference, candidate, *, ordered: bool, decimals: int) -> bool:
    """`True` if the rows match for some assignment of reference columns to distinct candidate
    columns, as a multiset, or in order if `ordered`. Numbers are compared at `decimals`; an
    extra candidate column does not count against. Pure."""
    if len(reference) != len(candidate):
        return False
    if not reference:
        return True
    r = [tuple(_normalized(v, decimals) for v in row) for row in reference]
    c = [tuple(_normalized(v, decimals) for v in row) for row in candidate]
    width_r, width_c = len(r[0]), len(c[0])
    if width_c < width_r:
        return False
    columns_r = [Counter(f[i] for f in r) for i in range(width_r)]
    columns_c = [Counter(f[j] for f in c) for j in range(width_c)]
    compatible = [[j for j in range(width_c) if columns_c[j] == columns_r[i]]
                  for i in range(width_r)]
    for assignment in _assignments(compatible):
        projected = [tuple(f[j] for j in assignment) for f in c]
        if (projected == r) if ordered else (Counter(projected) == Counter(r)):
            return True
    return False


def _columns(rows, decimals: int) -> list[Counter]:
    """Each column of `rows` as a multiset of quantized values."""
    normalized = [tuple(_normalized(v, decimals) for v in row) for row in rows]
    width = len(normalized[0]) if normalized else 0
    return [Counter(f[i] for f in normalized) for i in range(width)]


def forbidden_sum_column(candidate, forbidden, *, decimals: int) -> bool:
    """`True` if a column of `candidate` is, as a multiset of quantized values, a column of
    `forbidden`; with no rows on a side there are no columns to repeat. Pure."""
    banned = _columns(forbidden, decimals)
    return any(c == b for c in _columns(candidate, decimals) for b in banned)


def check_forbidden(reference, forbidden, *, decimals: int) -> None:
    """Raises `ValueError` if a column of `forbidden` is one of `reference`: the rule would
    fail good answers, so the question is wrong."""
    if forbidden_sum_column(reference, forbidden, decimals=decimals):
        raise ValueError("a column of the forbidden query is a column of the reference")


@dataclass(frozen=True)
class Score:
    question: Question
    response: Response
    hit: bool
    first_attempt: bool
    forbidden_sum: bool = False
    ledgers_in_one_column: bool = False


def score(question: Question, response: Response,
          read: Callable[[str], list[tuple]]) -> Score:
    """A question without a reference is a hit only with `without_sql`; one with it, only with
    rows that match the reference's (both read whole by `read`) and no column equal to one of
    the forbidden query, read last. Raises `ValueError` on a broken forbidden query."""
    forbidden_sum = False
    if question.reference_sql is None:
        hit = response.result == "without_sql"
    elif response.result != "rows":
        hit = False
    else:
        assert response.sql is not None  # a response with rows always has its SQL (`flow`)
        reference = read(question.reference_sql)
        candidate = read(response.sql)
        hit = matches(reference, candidate,
                      ordered=question.ordered, decimals=question.decimals)
        if question.forbidden_sql is not None:
            forbidden = read(question.forbidden_sql)
            check_forbidden(reference, forbidden, decimals=question.decimals)
            if forbidden_sum_column(candidate, forbidden, decimals=question.decimals):
                hit, forbidden_sum = False, True
    in_one_column = (response.result == "rows" and response.sql is not None
                     and sql_review.joins_ledgers(response.sql))
    return Score(question, response, hit, hit and response.attempt_number == 1,
                 forbidden_sum, in_one_column)


def abstention_line(scores) -> str:
    """How many questions without a reference got `sql: null` and how many got SQL, and how
    many with one got `sql: null`. It only describes: nothing is scored. Pure."""
    without = [p for p in scores if p.question.reference_sql is None]
    answerable = [p for p in scores if p.question.reference_sql is not None]
    without_sql = sum(p.response.result == "without_sql" for p in without)
    return (f"abstention: unanswerable without SQL {without_sql}/{len(without)}"
            f" · unanswerable with SQL {len(without) - without_sql}/{len(without)}"
            f" · answerable without SQL {sum(p.response.result == 'without_sql' for p in answerable)}"
            f"/{len(answerable)}")
