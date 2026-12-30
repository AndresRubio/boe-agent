"""How the blocks of a report page are laid out in cards.

Pure, like `shape.py`: `shape` says what each line is, and this says which card a block goes in and
which consecutive measures are drawn together, with their bars in one column.

Invariant, held by `tests/web/test_layout.py`: every block comes out exactly once and in order
(`blocks_of` gives back the input). A block that does not fit the open card starts another one.

It is apart from `app.py` so random lines can test it without a database.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from boe_agent.web.shape import Block, ledger_of


@dataclass(frozen=True)
class Part:
    """A piece of a card's body.

    - `measures`: consecutive measures of one ledger, in a common grid. `caption` is the ledger named
      above them, or `None` if the card or the group above already names it.
    - `panel`: a `group` (in `blocks`) with the measures that follow it in `children`.
    - anything else: the kind of its only block."""

    kind: str
    blocks: tuple[Block, ...] = ()
    caption: str | None = None
    children: tuple["Part", ...] = ()


@dataclass(frozen=True)
class Card:
    """A card: its header (a `section` or `group` block, or `None`), its body and, on the cards of
    a ledger (coverage, home), the ledger."""

    header: Block | None
    parts: tuple[Part, ...] = field(default=())
    ledger: str | None = None


def _group_ledger(block: Block) -> str | None:
    """The ledger a `name [ledger]:` group names, or `None`."""
    for fragment in block.lines[0].fragments:
        if fragment.role == "ledger":
            return fragment.text
    return None


def _measure_runs(blocks: Sequence[Block], i: int, context: str | None) -> tuple[list[Part], int]:
    """The measures starting at `i`, one part per run of a ledger, and the index of the first block
    that is not a measure."""
    runs: list[Part] = []
    while i < len(blocks) and blocks[i].kind == "measure":
        ledger = ledger_of(blocks[i])
        j = i
        while j < len(blocks) and blocks[j].kind == "measure" and ledger_of(blocks[j]) == ledger:
            j += 1
        caption = ledger if ledger is not None and ledger != context else None
        runs.append(Part("measures", tuple(blocks[i:j]), caption=caption))
        i = j
    return runs, i


def parts(blocks: Sequence[Block], ledger: str | None = None) -> tuple[Part, ...]:
    """The body of a card. `ledger` is the card's, whose measures need no caption."""
    output: list[Part] = []
    i = 0
    while i < len(blocks):
        block = blocks[i]
        if block.kind == "group":
            children, i = _measure_runs(blocks, i + 1, _group_ledger(block) or ledger)
            output.append(Part("panel", (block,), children=tuple(children)))
        elif block.kind == "measure":
            children, i = _measure_runs(blocks, i, ledger)
            output.extend(children)
        else:
            output.append(Part(block.kind, (block,)))
            i += 1
    return tuple(output)


def by_header(blocks: Iterable[Block], opens: frozenset[str]) -> list[Card]:
    """A new card at each block whose kind is in `opens`; what comes before the first one goes in a
    card without a header."""
    cards: list[tuple[Block | None, list[Block]]] = []
    for block in blocks:
        if block.kind in opens:
            cards.append((block, []))
        elif cards:
            cards[-1][1].append(block)
        else:
            cards.append((None, [block]))
    return [Card(header, parts(body)) for header, body in cards]


def by_ledger(blocks: Iterable[Block]) -> list[Card]:
    """A card per run of lines of one ledger. A block without a ledger stays on the open card."""
    cards: list[tuple[str | None, list[Block]]] = []
    for block in blocks:
        ledger = ledger_of(block)
        if not cards or (ledger is not None and ledger != cards[-1][0]):
            cards.append((ledger, [block]))
        else:
            cards[-1][1].append(block)
    return [Card(None, parts(body, ledger), ledger=ledger) for ledger, body in cards]


def blocks_of(cards: Iterable[Card]) -> list[Block]:
    """The blocks of `cards` in the order they are drawn."""
    output: list[Block] = []

    def walk(parts: Iterable[Part]) -> None:
        for part in parts:
            output.extend(part.blocks)
            walk(part.children)

    for card in cards:
        if card.header is not None:
            output.append(card.header)
        walk(card.parts)
    return output
