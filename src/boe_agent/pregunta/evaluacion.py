"""Puntuar un modelo en las preguntas de la demo (diseño de la demo §6).

Capa `pregunta/`. Las preguntas, la normalización de SQL con la que se
comprueba que ninguna pregunta repite la plantilla de un ejemplo del prompt
(lo que se puntúa no se le enseñó al puntuado: la regla de P5) y la
comparación del resultado de una respuesta con el de la referencia (§6).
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

from boe_agent.pregunta.flujo import Respuesta

_PAQUETE_DATOS = "boe_agent.datos"
_NOMBRE = "preguntas_demo.csv"
_COLUMNAS = ["id", "tramo", "pregunta", "sql_referencia", "orden", "decimales", "notas"]


@dataclass(frozen=True)
class Pregunta:
    id: str
    tramo: str
    pregunta: str
    sql_referencia: str | None
    orden: bool
    decimales: int
    notas: str


def cargar_preguntas(*, ruta: Path | None = None) -> tuple[Pregunta, ...]:
    """Las filas de `preguntas_demo.csv`. Lanza `ValueError` si una columna o
    un valor no es de la forma del diseño §6."""
    texto = (ruta.read_text(encoding="utf-8") if ruta is not None else
             resources.files(_PAQUETE_DATOS).joinpath(_NOMBRE).read_text(encoding="utf-8"))
    lector = csv.DictReader(io.StringIO(texto))
    if lector.fieldnames != _COLUMNAS:
        raise ValueError(f"{_NOMBRE}: columnas {lector.fieldnames}")
    preguntas = []
    for f in lector:
        if f["tramo"] not in ("desarrollo", "reservado") or f["orden"] not in ("sí", "no"):
            raise ValueError(f"{_NOMBRE}: {f['id']}: tramo u orden fuera de la forma")
        preguntas.append(Pregunta(f["id"], f["tramo"], f["pregunta"].strip(),
                                  f["sql_referencia"].strip() or None, f["orden"] == "sí",
                                  int(f["decimales"]), f["notas"].strip()))
    return tuple(preguntas)


_LITERAL = re.compile(r"'(?:[^']|'')*'")
_NUMERO = re.compile(r"\b\d+(?:\.\d+)?\b")
_ALIAS = re.compile(r'\bas\s+(?:"[^"]*"|\w+)')


def normalizar_sql(sql: str) -> str:
    """`sql` en minúsculas, con cada literal de texto, cada número y el nombre
    que sigue a cada `as` cambiados por `?` y los espacios juntados: la
    plantilla, sin las constantes ni los alias.

    Por qué los alias: renombrar uno no hace otra consulta, y sin esto bastaba
    para que una pregunta evaluada pasara por distinta de un ejemplo."""
    texto = _NUMERO.sub("?", _LITERAL.sub("?", sql.lower()))
    texto = _ALIAS.sub("as ?", texto)
    return " ".join(texto.split())


def _normal(valor, decimales: int):
    if valor is None or isinstance(valor, bool):
        return valor
    if isinstance(valor, (int, float, Decimal)):
        try:
            return Decimal(str(valor)).quantize(Decimal(1).scaleb(-decimales))
        except InvalidOperation:
            # Infinito, NaN o más de 28 cifras: no se cuantiza, se compara tal cual.
            return valor
    if isinstance(valor, datetime) and valor.time() == datetime.min.time():
        return valor.date()
    if isinstance(valor, (date, str)):
        return valor
    return str(valor)


def _asignaciones(compatibles: list[list[int]], usadas=()):
    if not compatibles:
        yield ()
        return
    for j in compatibles[0]:
        if j not in usadas:
            for resto in _asignaciones(compatibles[1:], (*usadas, j)):
                yield (j, *resto)


def coincide(referencia, candidata, *, orden: bool, decimales: int) -> bool:
    """`True` si para alguna asignación de las columnas de la referencia a
    columnas distintas de la candidata las filas coinciden: como multiconjunto,
    o en orden si `orden`. Los números se comparan cuantizados a `decimales`;
    una columna de más en la candidata no cuenta en contra. Pura."""
    if len(referencia) != len(candidata):
        return False
    if not referencia:
        return True
    r = [tuple(_normal(v, decimales) for v in fila) for fila in referencia]
    c = [tuple(_normal(v, decimales) for v in fila) for fila in candidata]
    ancho_r, ancho_c = len(r[0]), len(c[0])
    if ancho_c < ancho_r:
        return False
    columnas_r = [Counter(f[i] for f in r) for i in range(ancho_r)]
    columnas_c = [Counter(f[j] for f in c) for j in range(ancho_c)]
    compatibles = [[j for j in range(ancho_c) if columnas_c[j] == columnas_r[i]]
                   for i in range(ancho_r)]
    for asignacion in _asignaciones(compatibles):
        proyectadas = [tuple(f[j] for j in asignacion) for f in c]
        if (proyectadas == r) if orden else (Counter(proyectadas) == Counter(r)):
            return True
    return False


@dataclass(frozen=True)
class Puntuacion:
    pregunta: Pregunta
    respuesta: Respuesta
    acierto: bool
    primer_intento: bool


def puntuar(pregunta: Pregunta, respuesta: Respuesta,
            leer: Callable[[str], list[tuple]]) -> Puntuacion:
    """Una pregunta sin referencia acierta sólo con `sin_sql`; una con
    referencia, sólo con filas que `coincide` con las suyas, leídas las dos
    enteras por `leer`."""
    if pregunta.sql_referencia is None:
        acierto = respuesta.resultado == "sin_sql"
    elif respuesta.resultado != "filas":
        acierto = False
    else:
        assert respuesta.sql is not None  # una respuesta con filas lleva siempre su SQL (`flujo`)
        acierto = coincide(leer(pregunta.sql_referencia), leer(respuesta.sql),
                           orden=pregunta.orden, decimales=pregunta.decimales)
    return Puntuacion(pregunta, respuesta, acierto, acierto and respuesta.intento == 1)
