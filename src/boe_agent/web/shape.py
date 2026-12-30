"""The shape of each line of a command's report, so a page can draw it.

`parse(lines)` turns printed lines into blocks (`Block`) of lines (`Line`), each cut into parts
(`Fragment`). Pure: no I/O, no Jinja, no links.

Invariants, held by `tests/web/test_shape.py`:
- No line is lost or changed: `all_lines(parse(x))` is `x` split on `"\\n"`, in order.
- The fragments of a line joined are the line, so no figure is added, removed or reformatted.
- A line is cut only at the commands' field separators, never inside a token: `links.link` works
  fragment by fragment, and a cut NIF would not be linked or masked.
A line no rule recognises comes out as `text`, so a pattern that drifts from a command fails silently.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from boe_agent.commands.coverage import DAYS_WITH_SUMMARY_FIGURE, SWEPT_MONTHS_FIGURE
from boe_agent.commands.delays import SNAPSHOT_LABEL


@dataclass(frozen=True)
class Fragment:
    """An exact piece of a line and its role in the drawing.

    Roles: `sep` (a separator the drawing hides and the text keeps: `·`, `=`, `: `, brackets, `#`),
    `indentation`, `label`, `ledger`, `fraction`, `pct`, `population`, `title`, `detail`, `cell`,
    `column_name`, `note`, `tally`, `key`, `name`, `datum`, `query`, `counter`, `text`."""

    text: str
    role: str


@dataclass(frozen=True)
class Line:
    """A printed line, its fragments and its indentation in steps of three spaces, rounded up
    (`_level`): the two-space rows of `search` are level 1."""

    text: str
    fragments: tuple[Fragment, ...]
    level: int


def _empty() -> Mapping:
    return MappingProxyType({})


@dataclass(frozen=True)
class Block:
    """A run of lines with one shape.

    `extra` holds what only that shape has, read from the text: `measure` has `pct`, `sense` and
    `ledger`; `table` has `header`, `rows`, `legend`, `footer` and `empty`; `group` has
    `empty`. It derives from `lines`, so it stays out of equality."""

    kind: str
    lines: tuple[Line, ...]
    extra: Mapping = field(default_factory=_empty, compare=False)


#: Measures of what was looked at, where 100 % is good. Every other measure counts rows with a
#: defect, where low is good, and the colour of the bar turns round with this.
HIGH_IS_GOOD_LABELS = (SWEPT_MONTHS_FIGURE, DAYS_WITH_SUMMARY_FIGURE)

#: Measures that are neither good nor bad, matched as substrings, with no alarm colour. `L0 discards`
#: are normal ingestion (BDNS answers with more than the window). Shared lots are how framework
#: agreements look. The snapshot says how much a cut table shows. BOE never says "not an SME".
NEUTRAL_LABELS = ("L0 discards", "money in shared lots", "lot with several awardees",
                  SNAPSHOT_LABEL, "SME mark")

#: The ledgers that open a `v_coverage` label (`ledger/figure`).
LEDGERS = ("grants", "contracts")

_CELL_SEP = " · "
_FIELD_SEP = "  "

_MEASURE = re.compile(
    r"^(?P<indentation> *)(?P<label>[^ ].*?): "
    r"(?P<num>[^ ]+)/(?P<denom>[^ ]+) = "
    r"(?P<pct>[0-9]+(?:\.[0-9]+)?%|no denominator|no key)"
    r"(?:(?P<opens>  \[)(?P<population>.*)(?P<closes>\]))?$"
)
_LEGEND = re.compile(r"^(?P<indentation> {3,})(?P<title>[^ ].*?)(?P<tally> \([0-9]+ rows\))$")
_FOOTER = re.compile(r"^(?P<indentation> {3,})(?P<note>… and [0-9]+ more(?: rows)?)$")
_NO_ROWS = re.compile(r"^(?P<indentation> *)(?P<note>\(no rows\))$")
#: A header cell: a column name, or the `label = numerator/denominator` with which `metrics` names a share.
_COLUMN = re.compile(r"^[a-z0-9_]+(?: = [a-z0-9_]+/[a-z0-9_]+)?$")
#: A group: `name:`, `name [ledger]:`, `name: (none)` and `name [ledger] (a note):`.
_GROUP = re.compile(
    r"^(?P<name>[^ :][^:]*?)(?P<ledger> \[[^\]]+\])?(?P<note> \([^()]*\))?(?P<colon>:)"
    r"(?P<empty> \(none\))?$"
)
_LIST = re.compile(r"^  [^ ]")
_SUMMARY = re.compile(
    r'^(?P<query>".*")(?P<colon>: )(?P<tallies>[0-9]+ [^ ·]+(?: · [0-9]+ [^ ·]+)*)$'
)
_WARNING = re.compile(r"^(?P<marker>WARNING: )(?P<rest>.*)$")
_ROW = re.compile(r"^(?P<month>[0-9]{4}-[0-9]{2})(?P<colon>: )(?P<rest>.*· p50 .*)$")


def _indent(text: str) -> int:
    return len(text) - len(text.lstrip(" "))


def _level(text: str) -> int:
    return -(-_indent(text) // 3)


def _line(text: str, fragments: list[Fragment]) -> Line:
    """A `Line` without empty fragments. It does not check that they join back into `text`: a silent
    fallback to one fragment here would hide the failure from the test that does."""
    return Line(text=text, fragments=tuple(p for p in fragments if p.text), level=_level(text))


def _split_indent(text: str) -> tuple[list[Fragment], str]:
    n = _indent(text)
    return [Fragment(text[:n], "indentation")], text[n:]


def _split_on(text: str, sep: str, role: str) -> list[Fragment]:
    """`text` as `role` fragments with `sep` fragments between them."""
    fragments: list[Fragment] = []
    for i, chunk in enumerate(text.split(sep)):
        if i:
            fragments.append(Fragment(sep, "sep"))
        fragments.append(Fragment(chunk, role))
    return fragments


def _cells(text: str, role: str) -> list[Fragment]:
    """A table line: its indentation and its cells."""
    fragments, rest = _split_indent(text)
    return fragments + _split_on(rest, _CELL_SEP, role)


def _is_header(text: str) -> bool:
    cells = text.strip(" ").split(_CELL_SEP)
    return len(cells) >= 2 and all(_COLUMN.match(c) for c in cells)


def _is_table_line(text: str) -> bool:
    """A ` · ` and three spaces or more. With two it is a row of `search`, whose name may hold a ` · `."""
    return _indent(text) >= 3 and _CELL_SEP in text


def _starts_with_label(text: str) -> bool:
    """`True` for a sentence with figures (`label: … · …`, the award route), not a row. No headerless
    row has `: ` in its first cell: dossier candidates start with the key (`nif:Q…`)."""
    rest = text.lstrip(" ")
    colon = rest.find(": ")
    return colon != -1 and colon < rest.find(_CELL_SEP)


# --- the fragments of each shape ---------------------------------------------


def _title_fragments(text: str) -> list[Fragment]:
    """`# key  name  · kind t`: key, name and detail, two spaces apart."""
    fragments = [Fragment("# ", "sep")]
    roles = ("key", "name")
    for i, chunk in enumerate(text[2:].split(_FIELD_SEP)):
        if i:
            fragments.append(Fragment(_FIELD_SEP, "sep"))
        fragments.append(Fragment(chunk, roles[i] if i < len(roles) else "detail"))
    return fragments


def _section_fragments(text: str) -> list[Fragment]:
    """`## title: detail`; without `: ` the title is the first word (`## v_metric_x [ledger] (N rows)`)."""
    body = text[3:]
    fragments = [Fragment("## ", "sep")]
    if ": " in body:
        title, detail = body.split(": ", 1)
        return fragments + [Fragment(title, "title"), Fragment(": ", "sep"), Fragment(detail, "detail")]
    title, space, detail = body.partition(" ")
    return fragments + [Fragment(title, "title"), Fragment(space + detail, "detail")]


def _measure(text: str) -> tuple[list[Fragment], dict] | None:
    m = _MEASURE.match(text)
    if m is None or _CELL_SEP in m["label"]:
        return None
    label = m["label"]
    ledger, _, figure = label.partition("/")
    ledger = ledger if figure and ledger in LEDGERS else None
    fragments = [Fragment(m["indentation"], "indentation")]
    if ledger is not None:
        fragments += [Fragment(ledger + "/", "ledger"), Fragment(figure, "label")]
    else:
        fragments.append(Fragment(label, "label"))
    fragments += [
        Fragment(": ", "sep"),
        Fragment(f"{m['num']}/{m['denom']}", "fraction"),
        Fragment(" = ", "sep"),
        Fragment(m["pct"], "pct"),
    ]
    if m["opens"] is not None:
        fragments += [Fragment(m["opens"], "sep"), Fragment(m["population"], "population"),
                      Fragment(m["closes"], "sep")]
    pct = float(m["pct"][:-1]) if m["pct"].endswith("%") else None
    if any(e in label for e in NEUTRAL_LABELS):
        sense = "neutral"
    elif any(e in label for e in HIGH_IS_GOOD_LABELS):
        sense = "high_is_good"
    else:
        sense = "low_is_good"
    extra = {"pct": pct, "sense": sense, "ledger": ledger}
    return fragments, extra


def _group_fragments(m: re.Match) -> list[Fragment]:
    fragments = [Fragment(m["name"], "title")]
    if m["ledger"]:
        fragments += [Fragment(" [", "sep"), Fragment(m["ledger"][2:-1], "ledger"), Fragment("]", "sep")]
    if m["note"]:
        fragments += [Fragment(" ", "sep"), Fragment(m["note"][1:], "note")]
    fragments.append(Fragment(m["colon"], "sep"))
    if m["empty"]:
        fragments += [Fragment(" ", "sep"), Fragment(m["empty"][1:], "note")]
    return fragments


def _list_fragments(text: str) -> list[Fragment]:
    """A row of `search`, its fields two spaces apart: the key (or `—`), the name, a final `(n)`
    tally and, without a full NIF, a `no dossier: …` note."""
    fragments, rest = _split_indent(text)
    chunks = rest.split(_FIELD_SEP)
    for i, chunk in enumerate(chunks):
        if i:
            fragments.append(Fragment(_FIELD_SEP, "sep"))
        if i == 0:
            role = "key"
        elif i == len(chunks) - 1 and chunk.startswith("(") and chunk.endswith(")"):
            role = "tally"
        elif chunk.startswith("no dossier:"):
            role = "note"
        elif i == 1:
            role = "name"
        else:
            role = "datum"
        fragments.append(Fragment(chunk, role))
    return fragments


def _summary_fragments(m: re.Match) -> list[Fragment]:
    return [Fragment(m["query"], "query"), Fragment(m["colon"], "sep"),
            *_split_on(m["tallies"], _CELL_SEP, "counter")]


def _row_fragments(m: re.Match) -> list[Fragment]:
    return [Fragment(m["month"], "label"), Fragment(m["colon"], "sep"),
            *_split_on(m["rest"], _CELL_SEP, "datum")]


def _text_fragments(text: str) -> list[Fragment]:
    fragments, rest = _split_indent(text)
    return fragments + [Fragment(rest, "text")]


# --- the reader --------------------------------------------------------------


class _Table:
    """A table being read, its parts in the order they arrive."""

    def __init__(self, level: int):
        self.level = level
        self.lines: list[Line] = []
        self.legend: Line | None = None
        self.header: Line | None = None
        self.rows: list[Line] = []
        self.footer: Line | None = None

    def block(self) -> Block:
        return Block("table", tuple(self.lines), MappingProxyType({
            "header": self.header, "rows": tuple(self.rows),
            "legend": self.legend, "footer": self.footer,
            "empty": not self.rows,
        }))


class _Reader:
    """The closed blocks and the one still open, at most one: a table, a list or a warning.

    Each rule of `_RULES` returns `True` if the line is its own and it has placed it, and otherwise
    `False` without touching anything."""

    def __init__(self) -> None:
        self.blocks: list[Block] = []
        self._table: _Table | None = None
        self._list_lines: list[Line] | None = None
        self._warning: list[Line] | None = None
        self._awaiting_header = False

    def read(self, text: str) -> None:
        if not any(rule(self, text) for rule in self._RULES):
            self._single("text", _line(text, _text_fragments(text)))

    def close(self) -> None:
        if self._table is not None:
            self.blocks.append(self._table.block())
        if self._list_lines is not None:
            self.blocks.append(Block("listing", tuple(self._list_lines)))
        if self._warning is not None:
            self.blocks.append(Block("warning", tuple(self._warning)))
        self._table = self._list_lines = self._warning = None

    def _single(self, kind: str, line: Line, extra: dict | None = None) -> None:
        """A one-line block. Only a `section` leaves a header expected."""
        self.close()
        self.blocks.append(Block(kind, (line,), MappingProxyType(extra or {})))
        self._awaiting_header = kind == "section"

    def _open_table(self, text: str) -> _Table:
        self.close()
        self._table = _Table(_level(text))
        return self._table

    def _blank(self, text: str) -> bool:
        if text.strip(" "):
            return False
        self._single("empty", _line(text, _split_indent(text)[0]))
        return True

    def _title(self, text: str) -> bool:
        if not text.startswith("# "):
            return False
        self._single("title", _line(text, _title_fragments(text)))
        return True

    def _section(self, text: str) -> bool:
        if not text.startswith("## "):
            return False
        self._single("section", _line(text, _section_fragments(text)))
        return True

    def _measure_line(self, text: str) -> bool:
        measure = _measure(text)
        if measure is None:
            return False
        self._single("measure", _line(text, measure[0]), measure[1])
        return True

    def _no_rows(self, text: str) -> bool:
        m = _NO_ROWS.match(text)
        if m is None:
            return False
        self.close()
        table = _Table(_level(text))
        table.lines.append(_line(text, [Fragment(m["indentation"], "indentation"),
                                        Fragment(m["note"], "note")]))
        self.blocks.append(table.block())
        self._awaiting_header = False
        return True

    def _legend(self, text: str) -> bool:
        m = _LEGEND.match(text)
        if m is None or _CELL_SEP in text:
            return False
        table = self._open_table(text)
        table.legend = _line(text, [Fragment(m["indentation"], "indentation"),
                                    Fragment(m["title"], "title"),
                                    Fragment(m["tally"], "tally")])
        table.lines.append(table.legend)
        self._awaiting_header = True
        return True

    def _footer(self, text: str) -> bool:
        m = _FOOTER.match(text)
        if m is None or self._table is None:
            return False
        self._table.footer = _line(text, [Fragment(m["indentation"], "indentation"),
                                          Fragment(m["note"], "note")])
        self._table.lines.append(self._table.footer)
        self.close()
        self._awaiting_header = False
        return True

    def _table_line(self, text: str) -> bool:
        if not _is_table_line(text):
            return False
        current = self._table
        if current is not None and current.level != _level(text):
            current = None
        expects_header = (self._awaiting_header if current is None
                          else current.header is None and not current.rows)
        if expects_header and _is_header(text):
            table = current or self._open_table(text)
            table.header = _line(text, _cells(text, "column_name"))
            table.lines.append(table.header)
        elif current is not None or not _starts_with_label(text):
            table = current or self._open_table(text)
            row = _line(text, _cells(text, "cell"))
            table.rows.append(row)
            table.lines.append(row)
        else:
            return False
        self._awaiting_header = False
        return True

    def _group(self, text: str) -> bool:
        m = _GROUP.match(text)
        if m is None:
            return False
        self._single("group", _line(text, _group_fragments(m)), {"empty": m["empty"] is not None})
        return True

    def _list_row(self, text: str) -> bool:
        if not _LIST.match(text):
            return False
        if self._list_lines is None:
            self.close()
            self._list_lines = []
        self._list_lines.append(_line(text, _list_fragments(text)))
        self._awaiting_header = False
        return True

    def _summary(self, text: str) -> bool:
        m = _SUMMARY.match(text)
        if m is None:
            return False
        self._single("summary", _line(text, _summary_fragments(m)))
        return True

    def _opens_warning(self, text: str) -> bool:
        m = _WARNING.match(text)
        if m is None:
            return False
        # `_awaiting_header` is left alone: `metrics` puts a warning between a section and its header.
        self.close()
        self._warning = [_line(text, [Fragment(m["marker"], "label"), Fragment(m["rest"], "text")])]
        return True

    def _row(self, text: str) -> bool:
        m = _ROW.match(text)
        if m is None:
            return False
        self._single("row", _line(text, _row_fragments(m)))
        return True

    def _warning_continues(self, text: str) -> bool:
        if self._warning is None or _level(text) != 0:
            return False
        self._warning.append(_line(text, _text_fragments(text)))
        return True

    #: The first rule that recognises a line wins.
    _RULES = (_blank, _title, _section, _measure_line, _no_rows, _legend, _footer,
              _table_line, _group, _list_row, _summary, _opens_warning, _row, _warning_continues)


def split_lines(lines: Iterable[str]) -> list[str]:
    """Each item split on `"\\n"`: a warning of several lines is printed as one item."""
    return [chunk for line in lines for chunk in line.split("\n")]


def parse(lines: Iterable[str]) -> list[Block]:
    """The blocks of `lines`, in order. Each line goes into exactly one block, unchanged; what no
    rule of `_Reader` recognises is a `text` block."""
    reader = _Reader()
    for text in split_lines(lines):
        reader.read(text)
    reader.close()
    return reader.blocks


def all_lines(blocks: Iterable[Block]) -> list[str]:
    """The text of every line of `blocks`, in order: the input of `parse`, split."""
    return [line.text for block in blocks for line in block.lines]


def ledger_of(block: Block) -> str | None:
    """`grants` or `contracts` if the block's first line starts with `ledger/`, else `None`. Read from
    the text too, so a coverage line that is not a measure still goes on its ledger's card."""
    if block.kind == "measure":
        return block.extra.get("ledger")
    if not block.lines:
        return None
    ledger, slash, _ = block.lines[0].text.partition("/")
    return ledger if slash and ledger in LEDGERS else None
