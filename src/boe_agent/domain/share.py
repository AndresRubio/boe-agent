"""`Share`: a figure with its denominator and the name of its population."""

from __future__ import annotations

from decimal import Decimal
from typing import NamedTuple


class Share(NamedTuple):
    """A published figure with its denominator and population, so no percentage travels alone.

    `int` for counts and `Decimal` for money, never `float`."""

    numerator: int | Decimal
    denominator: int | Decimal
    population: str

    @property
    def percentage(self) -> float | None:
        """`None` for a zero denominator: publishing 0 % would reassure where nothing was measured."""
        if not self.denominator:
            return None
        return float(self.numerator) * 100 / float(self.denominator)
