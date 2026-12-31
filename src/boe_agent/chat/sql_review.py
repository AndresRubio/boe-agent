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
from boe_agent.chat.instructions import HOW_TO_SEARCH

REMOVED = "group by removed"
GROUPS_AGGREGATE = "group by over an aggregate"
NAME = "name compared as is"
LEDGERS_IN_ONE_COLUMN = "two ledgers in one column"
LEDGERS_ADDED = "two ledgers added"
VALUE_NOT_IN_LIST = "value outside the closed list"
NIF_NOT_ASKED = "nif the question does not give"
LOT_MONEY_REPEATED = "lot money repeated per awardee"

#: The closed lists, column -> values, as `schema.closed_lists` reads them.
Lists = Mapping[str, frozenset[str]]

#: Sent back for a `UNION` of the two ledgers. Short, so that it fits in
#: `instructions.MAX_ERROR_LENGTH` together with the message about a name.
LEDGERS_IN_ONE_COLUMN_MESSAGE = (
    "UNION stacks grant and contract figures in one column, and the two ledgers are never"
    " added: give each ledger its own column, with two subqueries and CROSS JOIN")

LEDGERS_ADDED_MESSAGE = (
    "the query adds with + in a text that reads grants and contracts, and the two ledgers are"
    " never added: give each figure in its own column, without the sum")

LOT_MONEY_REPEATED_MESSAGE = (
    "lot_amount is added once per awardee of each lot: add it up from contract_lots alone, and"
    " filter its lots with (notice_id, lot) IN (SELECT notice_id, lot FROM contract_awards"
    " WHERE ...)")

#: The columns of the prompt that hold names, and how each is searched (`HOW_TO_SEARCH`).
NAME_COLUMNS = {
    "awardee": "awardee",
    "beneficiary": "beneficiary",
    "administration": "grantors",
    "granting_body": "grantors",
    "buyer": "buyers",
    "department": "department",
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
#: What ends the FROM of a SELECT at its parenthesis level.
_FROM_END = re.compile(
    r"\b(?:where|group|having|order|limit|offset|fetch|window|union|intersect|except)\b", re.I)
_ADDS_UP = re.compile(r"\b(?:sum|avg)\s*\(", re.I)
#: The AS is optional, and the END of a CASE is no alias.
_LOT_AMOUNT_ALIAS = re.compile(
    r"\blot_amount\s+(?:as\s+)?(?!end\b)(\w+)\s*(?:,|\bfrom\b)", re.I)
_QUERY = re.compile(r"\s*(?:select|with)\b", re.I)
_SET_OPERATOR = re.compile(r"\b(?:union|intersect|except)\b", re.I)
_CTE_NAME = re.compile(
    r"(\w+)\s*(?:\([^()]*\)\s*)?\bas\s+(?:(?:not\s+)?materialized\s*)?\Z", re.I)
_FILTER = re.compile(r"\)\s*filter\s*\([^()]*\)", re.I)
_REPRESENTS_LOT = re.compile(r"\brepresents_lot\b", re.I)
#: What leaves one awardee per lot: one NIF, or the lots won alone.
_ONE_AWARDEE_PER_LOT = re.compile(
    r"\bawardee_nif\s*=\s*'|\bnot\s+(?:\w+\.)?lot_is_shared\b|\bawardees\s*=\s*1\b", re.I)
_OR = re.compile(r"\bor\b", re.I)
_JOIN = re.compile(r"\bjoin\b|,", re.I)
#: The lot in a join: `USING (…, lot)`, `a.lot = l.lot`, or the last of a row. `lot = '1'` is not.
_JOINED_BY_LOT = re.compile(
    r"\busing\s*\([^()]*\blot\b|\blot\s*\)?\s*=(?!\s*')|=\s*(?:\w+\.)?lot\b", re.I)
_GROUP_BY = re.compile(r"\s*\bgroup\s+by\b", re.I)
#: What ends the list of a GROUP BY at its parenthesis level.
_GROUP_BY_END = re.compile(
    r"\b(?:having|order|limit|offset|fetch|window|union|intersect|except)\b", re.I)
_NUMBER = re.compile(r"\s*(\d+)\s*")
_NAME_COLUMN = re.compile(
    rf"(?<![\w.\"])(?:\w+\.)?({'|'.join(NAME_COLUMNS)})\b", re.I)
_LITERAL_COMPARISON = re.compile(r"\s*(=|like\b|in\b(?=\s*\())\s*\(?\s*'", re.I)
_WRAPPER = re.compile(r"\b(?:lower|upper|unaccent|trim|btrim)\s*\(\s*\Z", re.I)
_CLOSURE = re.compile(r"\s*\)")
#: Only `UNION` stacks rows of both branches: `INTERSECT` and `EXCEPT` give values of one side.
_UNION = re.compile(r"\bunion\b", re.I)
#: A sum of two figures. `day + 1`, `day + INTERVAL '7 days'`, `day + '7 days'::interval` and
#: `day + make_interval(…)` move a date.
_PLUS = re.compile(
    r"\+(?!\s*(?:\d|(?:make_)?interval\b|'_*'\s*::\s*interval\b))", re.I)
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
    """A message per search form with a column compared by `=`, `LIKE` or `IN` with a literal.
    Columns of one form share a message, or the retry would cut it."""
    views: dict[str, str] = {}
    for m in _NAME_COLUMN.finditer(mask):
        after = m.end()
        # `lower(name) LIKE '…'` is still the name as it is.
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
                        f" ways: filter with {HOW_TO_SEARCH[shape]} instead")
    return messages


def _repeats_lot_money(mask: str) -> bool:
    """`True` if a `sum` or `avg` of `lot_amount` reads a FROM with a row per awardee.

    Each subquery is replaced, from the inside out, by the name of a relation that repeats lots
    or of one that does not, so every query is read as if it had none."""
    repeating = {"contract_awards", "v_award"}
    money = {"lot_amount", *(m.group(1).lower() for m in _LOT_AMOUNT_ALIAS.finditer(mask))}
    open_texts = [""]
    for c in mask:
        if c == "(":
            open_texts.append("")
        elif c == ")" and len(open_texts) > 1:
            inner = open_texts.pop()
            if not _QUERY.match(inner):
                open_texts[-1] += f"({inner})"
                continue
            adds_up, repeats = _reads_lots(inner, repeating, money)
            if adds_up:
                return True
            cte = _CTE_NAME.search(open_texts[-1])
            if cte is not None and repeats:
                repeating.add(cte.group(1).lower())
            open_texts[-1] += " contract_awards " if repeats else " contract_lots "
        else:
            open_texts[-1] += c
    return _reads_lots("(".join(open_texts), repeating, money)[0]


def _leaves_one_row_per_lot(condition: str, by_lot: bool) -> bool:
    """Whether `condition` keeps one row of each lot: the one marked in `v_award` or, in a join by
    lot, a single awardee. An OR outside parentheses lets the other awardees back in."""
    if _REPRESENTS_LOT.search(condition):
        return True
    return (by_lot and _ONE_AWARDEE_PER_LOT.search(condition) is not None
            and _first_at_level(_OR, condition, 0, len(condition), _depths(condition), 0) is None)


def _reads_lots(query: str, repeating: set[str], money: set[str]) -> tuple[bool, bool]:
    """Of a query without subqueries: whether it adds up the money of a lot once per awardee,
    and whether its own rows repeat a lot."""
    relation = re.compile(rf"(?:\b(?:from|join)\b|[,(])\s*(?:lateral\s+)?(?:\w+\.)?"
                          rf"(?:{'|'.join(map(re.escape, sorted(repeating)))})\b", re.I)
    amount = re.compile(rf"\b(?:{'|'.join(map(re.escape, sorted(money)))})\b", re.I)
    repeats = False
    for branch in _SET_OPERATOR.split(query):
        depth = _depths(branch)
        select = _SELECT.search(branch)
        start = None if select is None else _first_at_level(
            _FROM, branch, select.end(), len(branch), depth, 0)
        if select is None or start is None:
            continue
        end_at = _first_at_level(_FROM_END, branch, start, len(branch), depth, 0)
        end_at = len(branch) if end_at is None else end_at
        # Joined by the notice alone, a lot comes back once per award of the notice.
        by_lot = not _JOIN.search(branch, start, end_at) or _JOINED_BY_LOT.search(branch, start)
        if (not relation.search(branch, start, end_at)
                or _leaves_one_row_per_lot(branch[start:], bool(by_lot))):
            continue
        for call in _ADDS_UP.finditer(branch):
            closing = next((i for i in range(call.end(), len(branch))
                            if depth[i] <= depth[call.start()]), len(branch))
            only = _FILTER.match(branch, closing)
            until = closing if only is None else only.end()
            if (amount.search(branch, call.end(), closing)
                    and not _leaves_one_row_per_lot(branch[call.end():until], bool(by_lot))):
                return True, True
        head = _SELECT_HEAD.match(branch, select.end())
        items = _split(branch, select.end(), start, depth, 0)
        repeats |= not (head is not None and "distinct" in head.group().lower()
                        or _GROUP_BY.search(branch, start) or all(map(_is_aggregate, items)))
    return False, repeats


def _literal(sql: str, m: re.Match) -> str:
    """The text of the literal of `sql` at the span of `m` in the mask, without its quotes and
    with doubled quotes undone."""
    return sql[m.start() + 1:m.end() - 1].replace("''", "'")


def _enumerate_names(field_values) -> str:
    """`A, B, C or D`, sorted."""
    *before, last = sorted(field_values)
    return f"{', '.join(before)} or {last}" if before else last


def _outside_values(mask: str, sql: str, lists: Lists) -> list[str]:
    """A message per closed-list column compared with `=` or `IN` to a literal that is not a
    value of the column. A wrapped column (`lower(procedure) = 'abierto'`) passes."""
    if not lists:
        return []
    column_name = re.compile(rf"(?<![\w.\"])(?:\w+\.)?({'|'.join(map(re.escape, lists))})\b", re.I)
    bad: dict[str, list[str]] = {}
    for m in column_name.finditer(mask):
        name = m.group(1).lower()
        comparison = _EQUALS_LITERAL.match(mask, m.end()) or _IN_LITERALS.match(mask, m.end())
        if comparison is None:
            continue
        valid = lists[name]
        if not valid:
            # A ledger that is not loaded: nothing to compare with.
            continue
        for lit in _LITERAL.finditer(mask, comparison.start(), comparison.end()):
            value = _literal(sql, lit)
            if value not in valid and value not in bad.setdefault(name, []):
                bad[name].append(value)
    messages = []
    for name, field_values in bad.items():
        if field_values:
            rejected = " or ".join(f"'{v}'" for v in field_values)
            messages.append(f"{name} cannot be {rejected}: it is {_enumerate_names(lists[name])}")
    return messages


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


def _with_both_ledgers(pattern: re.Pattern, sql: str) -> bool:
    """`True` if `pattern` is in `sql` outside literals, quoted identifiers and comments, and
    `sql` names relations of both ledgers (`ledgers.by_names`). The whole text is read, since a
    CTE carries a ledger into another part under another name; it errs towards warning too
    much."""
    return (bool(pattern.search(_mask(sql)))
            and ledgers.by_names(sql) == {ledgers.GRANTS, ledgers.CONTRACTS})


def joins_ledgers(sql: str) -> bool:
    """`True` if a `UNION` of `sql` can stack rows of the two ledgers."""
    return _with_both_ledgers(_UNION, sql)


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
    # Closed-list values, NIFs and lot money go before names and UNION: `instructions.retry` cuts the
    # hint at the end, and these are short and say what to write.
    outside = _outside_values(mask, sql, lists or {})
    if outside:
        triggered.append(VALUE_NOT_IN_LIST)
        problems += outside
    foreign_entries = _foreign_nifs(mask, sql, question)
    if foreign_entries:
        triggered.append(NIF_NOT_ASKED)
        problems += foreign_entries
    if _repeats_lot_money(mask):
        triggered.append(LOT_MONEY_REPEATED)
        problems.append(LOT_MONEY_REPEATED_MESSAGE)
    names = _names(mask)
    if names:
        triggered.append(NAME)
        problems += names
    if joins_ledgers(sql):
        triggered.append(LEDGERS_IN_ONE_COLUMN)
        problems.append(LEDGERS_IN_ONE_COLUMN_MESSAGE)
    if _with_both_ledgers(_PLUS, sql):
        triggered.append(LEDGERS_ADDED)
        problems.append(LEDGERS_ADDED_MESSAGE)
    return ReviewOutcome(sql, tuple(triggered), tuple(problems))


def hint(sql_review: ReviewOutcome) -> str:
    """What goes back to the model with the retry: the problems, on one line."""
    return "; ".join(sql_review.problems)


def caveats(sql_review: ReviewOutcome) -> tuple[str, ...]:
    """What the card warns about when reviewed SQL runs as it is on the second attempt: the
    problems but the `UNION` one, which has its own warning on the card."""
    return tuple(p for p in sql_review.problems if p != LEDGERS_IN_ONE_COLUMN_MESSAGE)
