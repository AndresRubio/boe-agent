"""El periodo de meses enteros que piden los informes: `metricas` (A8) y
`cobertura` (A8b).

Capa `dominio/`: sólo la librería estándar. Estaba en `comandos/metricas.py`,
y `comandos/cobertura.py` no puede importarlo de ahí, porque `metricas`
importa `cobertura` (`lineas_periodo`); la página `/metricas` lo sigue
nombrando `metricas.Periodo`, que `metricas` reexporta (diseño
`2026-10-17-unidad-a8b-cobertura-periodo-design.md`, DA8b-6).

Invariantes:
- Un periodo son meses enteros (DA8-1): `primero` y `ultimo` son el día 1 del
  primer y del último mes pedidos, los dos incluidos, y la base lo lee
  semiabierto, `fecha >= desde AND fecha < hasta`.
- Los dos ajustes que lee `v_periodo` (`0033`, `0036`) salen de las fechas y
  nunca del texto que tecleó nadie (`Periodo.ajustes`).
- `leer_periodo` es pura: no toca la base.
"""

import re
from collections.abc import Sequence
from datetime import date
from typing import NamedTuple

#: Los dos ajustes que lee `v_periodo` (`0033`): el primer día del primer
#: mes y el primer día del mes siguiente al último (semiabierto). Atados al
#: SQL por `tests/db/test_cobertura_texto.py`.
AJUSTE_DESDE = "boe.periodo_desde"
AJUSTE_HASTA = "boe.periodo_hasta"

#: Un mes: cuatro cifras ASCII, guion y 01–12. `[0-9]` y no `\d`, que en
#: Python casa también con cifras de otras escrituras.
_MES = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")

#: La línea de las fechas (B10, dicho y no arreglado): los dos libros se
#: fechan por sucesos distintos. La imprimen `metricas` y, con un periodo,
#: `cobertura`.
LINEA_DE_FECHAS = (
    "fechas: una concesión cuenta en el mes de su día de concesión, y un contrato en el"
    " del día en que el BOE publicó su anuncio (dos sucesos distintos)"
)


class PeriodoNoValido(ValueError):
    """Los argumentos no son un periodo: un mes mal escrito, uno al revés o
    más de dos. El mensaje dice cuál."""


class Periodo(NamedTuple):
    """Meses enteros: `primero` y `ultimo` son el día 1 del primer y del
    último mes pedidos, los dos incluidos (DA8-1)."""

    primero: date
    ultimo: date

    @property
    def desde(self) -> date:
        """El primer día del periodo."""
        return self.primero

    @property
    def hasta(self) -> date:
        """El primer día FUERA del periodo: el 1 del mes siguiente al último.
        Lanza `ValueError` tras diciembre de 9999."""
        return _mes_siguiente(self.ultimo)

    def meses(self) -> list[str]:
        """Los meses del periodo, `AAAA-MM`, en orden."""
        meses, mes = [], self.primero
        while mes <= self.ultimo:
            # Con ceros a mano: `strftime` de glibc escribe el año 1 como `1`, y
            # el de macOS como `0001` (el CI corre en Linux).
            meses.append(f"{mes.year:04d}-{mes.month:02d}")
            mes = _mes_siguiente(mes)
        return meses

    def ajustes(self) -> dict[str, str]:
        """Los dos ajustes de `v_periodo`, de las fechas y nunca del texto
        que tecleó nadie."""
        return {AJUSTE_DESDE: self.desde.isoformat(), AJUSTE_HASTA: self.hasta.isoformat()}

    def rotulo(self) -> str:
        """`2025-02 (1 mes pedido)` o `2025-01..2025-03 (3 meses pedidos)`:
        con su cuenta, como toda población publicada."""
        meses = self.meses()
        if len(meses) == 1:
            return f"{meses[0]} (1 mes pedido)"
        return f"{meses[0]}..{meses[-1]} ({len(meses)} meses pedidos)"


def _mes_siguiente(mes: date) -> date:
    return date(mes.year + 1, 1, 1) if mes.month == 12 else date(mes.year, mes.month + 1, 1)


def _leer_mes(texto: str) -> date:
    if not _MES.fullmatch(texto):
        raise PeriodoNoValido(f"{texto!r} no es un mes AAAA-MM (de 01 a 12)")
    try:
        return date(int(texto[:4]), int(texto[5:]), 1)
    except ValueError as exc:  # el año 0000
        raise PeriodoNoValido(f"{texto!r} no es un mes AAAA-MM (de 01 a 12)") from exc


def leer_periodo(argumentos: Sequence[str]) -> Periodo | None:
    """`None` sin argumentos (todo lo cargado); un `Periodo` de un mes con
    uno; de uno a otro, incluidos, con dos. Lanza `PeriodoNoValido` con un
    mes mal escrito, con el primero después del segundo o con más de dos.
    Pura: no toca la base.

    Por qué meses enteros (DA8-1): toda cifra de cobertura con periodo es
    mensual o diaria, y `fin_de_mes` y `pares_repetidos` cuentan meses; un
    periodo cortado a mitad de mes las haría parciales sin decirlo."""
    if len(argumentos) > 2:
        raise PeriodoNoValido(f"como mucho dos meses, y llegaron {len(argumentos)} argumentos")
    if not argumentos:
        return None
    primero = _leer_mes(argumentos[0])
    ultimo = _leer_mes(argumentos[-1])
    if primero > ultimo:
        raise PeriodoNoValido(f"{argumentos[0]} es posterior a {argumentos[-1]}")
    try:
        _mes_siguiente(ultimo)
    except ValueError as exc:  # diciembre de 9999: no hay mes siguiente
        raise PeriodoNoValido(f"{argumentos[-1]} no tiene mes siguiente") from exc
    return Periodo(primero, ultimo)
