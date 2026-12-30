"""Review of the model's SQL before it runs.

Catches known mistakes the prompt already forbids, with regular expressions over a masked
copy of the text (there is no SQL parser). A closed-list value is checked only when the
caller passes `lists`, and a NIF only when it passes `question`.

It asks only for what the prompt asks: no reference query or prompt example triggers
anything. The mask has the length of the original, so a position in one is the same in the
other. What it does not understand passes, and Postgres reports whatever error is left.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from boe_agent.domain.nif import CIF, DNI, NIE
from boe_agent.chat import lexicon, ledgers
from boe_agent.chat.instructions import HOW_TO_SEARCH, LOTS_SUM

REMOVED = "group by removed"
GROUPS_AGGREGATE = "group by over an aggregate"
LOT = "lot_amount without represents_lot"
NAME = "name compared as is"
LEDGERS_IN_ONE_COLUMN = "two ledgers in one column"
VALUE_NOT_IN_LIST = "value outside the closed list"
NIF_NOT_ASKED = "nif the question does not give"

#: The closed lists, column -> relation -> values, as `schema.closed_lists` reads them.
Lists = Mapping[str, Mapping[str, frozenset[str]]]

#: Sent back for a `UNION` of the two ledgers. Short, so that it fits in
#: `instructions.MAX_ERROR_LENGTH` together with the message about a name.
LEDGERS_IN_ONE_COLUMN_MESSAGE = (
    "UNION stacks grant and contract figures in one column, and the two ledgers are never"
    " added: give each ledger its own column, with two subqueries and CROSS JOIN")

#: The chat's columns that hold names, and how each is searched (`HOW_TO_SEARCH`).
#: `level1` is not here: it is a closed list.
NAME_COLUMNS = {
    "awardee_raw": "awardee",
    "preferred_name": "beneficiary",
    "name_raw": "beneficiary",
    "beneficiary_raw": "beneficiary",
    "level2": "grantors",
    "level3": "grantors",
    "level2_raw": "grantors",
    "level3_raw": "grantors",
    "buyer_raw": "buyers",
    "department_raw": "buyers",
}

_AGGREGATES = (
    "count", "sum", "avg", "min", "max", "array_agg", "string_agg", "bool_and", "bool_or",
    "every", "json_agg", "jsonb_agg", "json_object_agg", "jsonb_object_agg", "stddev",
    "stddev_pop", "stddev_samp", "variance", "var_pop", "var_samp", "percentile_cont",
    "percentile_disc", "mode",
)
_AGGREGATE_CALL = re.compile(rf"\b(?:{'|'.join(_AGGREGATES)})\s*\(", re.I)
_SUBQUERY_OR_WINDOW = re.compile(r"\b(?:select|over)\b", re.I)

#: What is not SQL.
_MASK_PATTERN = re.compile(
    f"{lexicon.STRING}|{lexicon.BETWEEN_QUOTES}|{lexicon.COMMENT_PATTERN}", re.S)
_SELECT = re.compile(r"\bselect\b", re.I)
_SELECT_HEAD = re.compile(r"\s*(?:distinct\s+on\s*\(|distinct\b|all\b)?", re.I)
_FROM = re.compile(r"\bfrom\b", re.I)
_GROUP_BY = re.compile(r"\s*\bgroup\s+by\b", re.I)
#: What ends the list of a GROUP BY at its parenthesis level.
_GROUP_BY_END = re.compile(
    r"\b(?:having|order|limit|offset|fetch|window|union|intersect|except)\b", re.I)
_NUMBER = re.compile(r"\s*(\d+)\s*")
_LOT_SUM = re.compile(r"\bsum\s*\(\s*(?:distinct\s+)?(?:\w+\.)?lot_amount\s*\)", re.I)
_NAME_COLUMN = re.compile(
    rf"(?<![\w.\"])(?:\w+\.)?({'|'.join(NAME_COLUMNS)})\b", re.I)
_LITERAL_COMPARISON = re.compile(r"\s*(=|like\b)\s*'", re.I)
_WRAPPER = re.compile(r"\b(?:lower|upper|unaccent|trim|btrim)\s*\(\s*\Z", re.I)
_CLOSURE = re.compile(r"\s*\)")
#: Only `UNION` stacks rows of both branches: `INTERSECT` and `EXCEPT` give values of one side.
_UNION = re.compile(r"\bunion\b", re.I)
#: A literal in the mask (its quotes and the filler), and the two ways a list column is
#: compared with literals: `= '…'` and `IN ('…', '…')`.
_LITERAL = re.compile(r"'_*'")
_EQUALS_LITERAL = re.compile(r"\s*=\s*'_*'")
_IN_LITERALS = re.compile(r"\s+in\s*\(\s*'_*'(?:\s*,\s*'_*')*\s*\)", re.I)
_NIF_PREFIX = re.compile(r"^nif:", re.I)
_SEPARATORS = re.compile(r"[\s.\-]")


@dataclass(frozen=True)
class ReviewOutcome:
    """`sql` is what runs (rewritten if a GROUP BY was removed); `triggered`, the checks that
    fired, each once and in order; `problems`, what goes back to the model, one message each."""
    sql: str
    triggered: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()


def _mask(sql: str) -> str:
    """`sql` with the inside of each literal and quoted identifier filled in, and each comment
    blanked, at the same length."""
    def redact(m: re.Match) -> str:
        text = m.group(0)
        if text.startswith(("--", "/*")):
            return re.sub(r"[^\n]", " ", text)
        return text[0] + "_" * (len(text) - 2) + text[-1]
    return _MASK_PATTERN.sub(redact, sql)


def _depths(mask: str) -> list[int]:
    """The parenthesis and bracket depth before each character, so that the comma of
    `ARRAY[1, 2]` does not split the SELECT list."""
    output, level = [], 0
    for c in mask:
        if c in ")]":
            level -= 1
        output.append(level)
        if c in "([":
            level += 1
    return output


def _split(mask: str, start: int, end_at: int, depth: list[int], level: int) -> list[str]:
    """`mask[start:end_at]` split at the commas of `level`."""
    chunks, since = [], start
    for i in range(start, end_at):
        if mask[i] == "," and depth[i] == level:
            chunks.append(mask[since:i])
            since = i + 1
    chunks.append(mask[since:end_at])
    return chunks


def _first_at_level(pattern: re.Pattern, mask: str, since: int, until: int,
                    depth: list[int], level: int) -> int | None:
    for m in pattern.finditer(mask, since, until):
        if depth[m.start()] == level:
            return m.start()
    return None


def _is_aggregate(item: str) -> bool:
    return bool(_AGGREGATE_CALL.search(item)) and not _SUBQUERY_OR_WINDOW.search(item)


def _group_by(mask: str, depth: list[int]) -> tuple[list[tuple[int, int]], list[str]]:
    """The `(start, end_at)` spans of each GROUP BY that can be removed, and a message for
    each one that points at an aggregate and cannot."""
    remove, problems = [], []
    for g in _GROUP_BY.finditer(mask):
        level = depth[g.end() - 1]
        # This GROUP BY's SELECT: the last one before it at the same level, without leaving it.
        select_start = None
        for s in _SELECT.finditer(mask, 0, g.start()):
            if depth[s.start()] == level and min(depth[s.start():g.start()] or [level]) >= level:
                select_start = s.end()
        if select_start is None:
            continue
        head = _SELECT_HEAD.match(mask, select_start)
        list_start = select_start if head is None else head.end()
        list_end = _first_at_level(_FROM, mask, list_start, g.start(), depth, level)
        items = _split(mask, list_start, g.start() if list_end is None else list_end,
                       depth, level)
        # The GROUP BY list runs to its end at this level, or until leaving it.
        end_at = next((i for i in range(g.end(), len(mask)) if depth[i] < level), len(mask))
        cutoff = _first_at_level(_GROUP_BY_END, mask, g.end(), end_at, depth, level)
        end_at = end_at if cutoff is None else cutoff
        keys = _split(mask, g.end(), end_at, depth, level)
        positions = [int(m.group(1)) for c in keys if (m := _NUMBER.fullmatch(c))]
        to_an_aggregate = [n for n in positions if 1 <= n <= len(items) and _is_aggregate(items[n - 1])]
        if not to_an_aggregate:
            continue
        if len(positions) == len(keys) and all(_is_aggregate(i) for i in items):
            # From the space before GROUP BY to the last number, so what follows (` ORDER BY`,
            # `)`) keeps its space.
            remove.append((g.start(), g.end() + len(mask[g.end():end_at].rstrip())))
        else:
            problems.append(
                f"GROUP BY {to_an_aggregate[0]} points at an aggregate of the SELECT list, and"
                " Postgres does not group by an aggregate: group only by the other columns")
    return remove, problems


def _names(mask: str) -> list[str]:
    """A message per search form with a column compared by `=` or `LIKE` with a literal.
    Columns of one form share a message, or the retry would cut it."""
    views: dict[str, str] = {}
    for m in _NAME_COLUMN.finditer(mask):
        after = m.end()
        # `lower(name) LIKE '…'` is still the name as it is; `normalize_search(name) LIKE …`
        # is the prompt's form.
        closed = _CLOSURE.match(mask, after)
        if closed is not None and _WRAPPER.search(mask, 0, m.start()):
            after = closed.end()
        comparison = _LITERAL_COMPARISON.match(mask, after)
        if comparison is not None:
            views.setdefault(m.group(1).lower(), comparison.group(1).upper())
    by_shape: dict[str, dict[str, str]] = {}
    for column_name, op in views.items():
        by_shape.setdefault(NAME_COLUMNS[column_name], {})[column_name] = op
    messages = []
    for shape, columns in by_shape.items():
        *before, last = columns
        subject = f"{', '.join(before)} and {last} are" if before else f"{last} is"
        ops = " and ".join(dict.fromkeys(columns.values()))
        messages.append(f"{subject} compared as is with {ops}, and a source writes a name many"
                        f" ways: {HOW_TO_SEARCH[shape]}")
    return messages


def _literal(sql: str, m: re.Match) -> str:
    """The text of the literal of `sql` at the span of `m` in the mask, without its quotes and
    with doubled quotes undone."""
    return sql[m.start() + 1:m.end() - 1].replace("''", "'")


def _enumerate_names(field_values) -> str:
    """`A, B, C or D`, sorted."""
    *before, last = sorted(field_values)
    return f"{', '.join(before)} or {last}" if before else last


def _values_message(
    name: str, field_values: list[str], by_relation: Mapping[str, frozenset[str]]
) -> str:
    """Which `field_values` the column `name` does not have, and the ones each relation has."""
    # Relations with the same values go together: `grants` stores `level1` in capitals,
    # `grantors` in lower case.
    groups: dict[frozenset[str], list[str]] = {}
    for relation, listing in by_relation.items():
        if listing:
            groups.setdefault(listing, []).append(relation)
    lists_text = "; ".join(f"in {' and '.join(relations)}, {_enumerate_names(listing)}"
                           for listing, relations in groups.items())
    rejected = " or ".join(f"'{v}'" for v in field_values)
    return f"{name} cannot be {rejected}: {lists_text}"


def _outside_values(mask: str, sql: str, lists: Lists) -> list[str]:
    """A message per closed-list column compared with `=` or `IN` to a literal that is a
    value of none of its relations. A wrapped column (`lower(level1) = 'state'`) passes."""
    if not lists:
        return []
    column_name = re.compile(rf"(?<![\w.\"])(?:\w+\.)?({'|'.join(map(re.escape, lists))})\b", re.I)
    bad: dict[str, list[str]] = {}
    for m in column_name.finditer(mask):
        name = m.group(1).lower()
        comparison = _EQUALS_LITERAL.match(mask, m.end()) or _IN_LITERALS.match(mask, m.end())
        if comparison is None:
            continue
        valid = frozenset().union(*lists[name].values())
        if not valid:
            # No rows in those relations (a ledger not loaded): nothing to compare with.
            continue
        for lit in _LITERAL.finditer(mask, comparison.start(), comparison.end()):
            value = _literal(sql, lit)
            if value not in valid and value not in bad.setdefault(name, []):
                bad[name].append(value)
    return [_values_message(name, field_values, lists[name])
            for name, field_values in bad.items() if field_values]


def _nif_of(literal: str) -> str | None:
    """The NIF `literal` is (`A08435356`, `nif:A08435356`), in capitals, or `None`."""
    value = _NIF_PREFIX.sub("", literal.strip()).upper()
    return value if DNI.match(value) or NIE.match(value) or CIF.match(value) else None


def _foreign_nifs(mask: str, sql: str, question: str) -> list[str]:
    """A message with the NIFs of the literals of `sql` that `question` does not give, in
    order of the text. The question is read without spaces, dots or hyphens, so
    `A-08435356` counts as `A08435356`. Without a question, nothing."""
    if not question:
        return []
    compact = _SEPARATORS.sub("", question).upper()
    foreign_entries: list[str] = []
    for m in _LITERAL.finditer(mask):
        value = _nif_of(_literal(sql, m))
        if value is not None and value not in compact and value not in foreign_entries:
            foreign_entries.append(value)
    if not foreign_entries:
        return []
    if len(foreign_entries) == 1:
        return [f"the SQL uses the NIF {foreign_entries[0]} and the question does not give it:"
                " remove that NIF and search by the name the question gives"]
    return [f"the SQL uses the NIFs {' and '.join(foreign_entries)} and the question does not"
            " give them: remove those NIFs and search by the name the question gives"]


def joins_ledgers(sql: str) -> bool:
    """`True` if `sql` has a `UNION` outside literals, quoted identifiers and comments, and
    names relations of both ledgers (`ledgers.by_names`). The whole text is read, since a CTE
    carries a ledger into a branch under another name; it errs towards warning too much."""
    return (bool(_UNION.search(_mask(sql)))
            and ledgers.by_names(sql) == {ledgers.GRANTS, ledgers.CONTRACTS})


def review(sql: str, *, question: str = "", lists: Lists | None = None) -> ReviewOutcome:
    """The review of `sql`, already through `guard.run_check`. With `lists` it also checks
    closed-list values; with `question`, that each NIF of a literal appears in it."""
    mask = _mask(sql)
    depth = _depths(mask)
    triggered: list[str] = []
    problems: list[str] = []
    remove, is_grouped = _group_by(mask, depth)
    if remove:
        triggered.append(REMOVED)
        for start, end_at in reversed(remove):
            sql = sql[:start] + sql[end_at:]
            mask = mask[:start] + mask[end_at:]
    if is_grouped:
        triggered.append(GROUPS_AGGREGATE)
        problems += is_grouped
    if _LOT_SUM.search(mask) and not re.search(r"\brepresents_lot\b", mask, re.I):
        triggered.append(LOT)
        problems.append(f"lot_amount repeats on every awardee of the lot: use {LOTS_SUM}")
    # Closed-list values and NIFs go before names and UNION: `instructions.retry` cuts the
    # hint at the end, and these are short and say which value to use.
    outside = _outside_values(mask, sql, lists or {})
    if outside:
        triggered.append(VALUE_NOT_IN_LIST)
        problems += outside
    foreign_entries = _foreign_nifs(mask, sql, question)
    if foreign_entries:
        triggered.append(NIF_NOT_ASKED)
        problems += foreign_entries
    names = _names(mask)
    if names:
        triggered.append(NAME)
        problems += names
    if joins_ledgers(sql):
        triggered.append(LEDGERS_IN_ONE_COLUMN)
        problems.append(LEDGERS_IN_ONE_COLUMN_MESSAGE)
    return ReviewOutcome(sql, tuple(triggered), tuple(problems))


def hint(sql_review: ReviewOutcome) -> str:
    """What goes back to the model with the retry: the problems, on one line."""
    return "; ".join(sql_review.problems)


def caveats(sql_review: ReviewOutcome) -> tuple[str, ...]:
    """What the card warns about when reviewed SQL runs as it is on the second attempt: the
    problems but the `UNION` one, which has its own warning on the card."""
    return tuple(p for p in sql_review.problems if p != LEDGERS_IN_ONE_COLUMN_MESSAGE)
