"""What someone typed to ask for a dossier: a NIF, something masked or a text.

- Masked input is recognised before any NIF shape and before any search.
- A `*` anywhere is `Masked`, a wildcard too: the search has none.
- A NIF is never unmasked or completed."""

from __future__ import annotations

from dataclasses import dataclass

from boe_agent.domain import nif as shapes
from boe_agent.domain.mask import contains_mask


@dataclass(frozen=True)
class Nif:
    """An input shaped like a published NIF, without spaces and in upper case."""

    value: str


@dataclass(frozen=True)
class Masked:
    """An input with `*`: it identifies nobody and is not searched."""


@dataclass(frozen=True)
class Text:
    """Anything else: a name to search, stripped."""

    value: str


#: The six shapes of `domain/nif.py`, in its order.
_SHAPES = (shapes.DNI, shapes.NIE, shapes.CIF, shapes.K, shapes.L, shapes.M)


def classify(text: str) -> Nif | Masked | Text:
    """Classifies what the user typed. Raises `ValueError` on a blank input.

    The mask goes first: one mask covers several sole traders, and grouping by it would profile natural persons."""
    stripped = text.strip()
    if not stripped:
        raise ValueError("the dossier input cannot be empty")
    if contains_mask(stripped):
        return Masked()
    compact = "".join(stripped.split()).upper()
    if any(shape.match(compact) for shape in _SHAPES):
        return Nif(compact)
    return Text(stripped)
