"""Puntuar un modelo en las preguntas de la demo (diseño de la demo §6).

Capa `pregunta/`. Esta tarea: las preguntas y la normalización de SQL con la
que se comprueba que ninguna pregunta repite la plantilla de un ejemplo del
prompt (lo que se puntúa no se le enseñó al puntuado: la regla de P5).
"""

import csv
import io
import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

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
