"""`Cuota`: una cifra con su denominador y el nombre de su población."""

from __future__ import annotations

from decimal import Decimal
from typing import NamedTuple


class Cuota(NamedTuple):
    """Una cifra publicada con su denominador y el nombre de su población
    pegados al valor, para que no se pueda publicar un porcentaje suelto.

    `numerador` y `denominador` son `int` para recuentos y `Decimal` para
    dinero, nunca `float`: para importes perdería exactitud."""

    numerador: int | Decimal
    denominador: int | Decimal
    poblacion: str

    @property
    def porcentaje(self) -> float | None:
        """`None` cuando el denominador es cero, no `0.0`.

        Una cuota sobre una población vacía no es "0 %", es una cuota sin
        denominador. Devolver cero publicaría una cifra tranquilizadora donde
        no hay nada medido."""
        if not self.denominador:
            return None
        return float(self.numerador) * 100 / float(self.denominador)
