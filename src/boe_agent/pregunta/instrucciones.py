"""Las reglas, los ejemplos y el orden de los mensajes del prompt (diseño de
la demo §5.1, 2 y §5.3).

Capa `pregunta/`, sin base ni red. Las reglas salen de AGENTS.md y de las
vistas; los ejemplos, de `datos/ejemplos_prompt.csv`, que no comparte ni
texto ni plantilla de SQL con las preguntas de evaluación (§6). `huella`
identifica el prompt congelado con el que se puntúa un modelo.
"""

import csv
import hashlib
import io
import json
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from boe_agent.pregunta.traductor import Mensaje

REGLAS = (
    'Responde sólo con un objeto JSON {"sql": ..., "explicacion": ...}.',
    "sql es UNA consulta de PostgreSQL 16 que empieza por SELECT o WITH, o null si los datos"
    " no pueden responder la pregunta.",
    "explicacion dice qué hace la consulta, en el idioma de la pregunta; nunca da cifras,"
    " porque la escribes antes de que existan las filas.",
    "Las filas vigentes son las de valid_to IS NULL; las vistas ya lo aplican.",
    "El dinero de una concesión es ayuda_equivalente, nunca importe.",
    "El dinero de contratos de un adjudicatario es importe_propio; el de un conjunto de lotes"
    " es importe_lote donde representa_al_lote; nunca sumes importe_adjudicacion.",
    "La fecha de un contrato es l0_documentos.ventana::date, unida por documento_id a través de"
    " (SELECT DISTINCT documento_id, ventana FROM l0_documentos); las fechas de una concesión"
    " son sus columnas fecha_*.",
    "Concesiones y contratos son dos libros: nunca sumes una cifra de uno con una del otro.",
    "Las vistas v_metrica_* ya aplican sus reglas: úsalas cuando respondan a la pregunta.",
    "Limita las listas a lo que se pide, con LIMIT.",
)

_PAQUETE_DATOS = "boe_agent.datos"
_NOMBRE_EJEMPLOS = "ejemplos_prompt.csv"


@dataclass(frozen=True)
class Ejemplo:
    pregunta: str
    sql: str | None
    explicacion: str


def cargar_ejemplos(*, ruta: Path | None = None) -> tuple[Ejemplo, ...]:
    """Las filas de `ejemplos_prompt.csv` (`pregunta,sql,explicacion`); un
    `sql` vacío es `None`. Lanza `ValueError` si falta una columna."""
    texto = (ruta.read_text(encoding="utf-8") if ruta is not None else
             resources.files(_PAQUETE_DATOS).joinpath(_NOMBRE_EJEMPLOS).read_text(
                 encoding="utf-8"))
    lector = csv.DictReader(io.StringIO(texto))
    if lector.fieldnames != ["pregunta", "sql", "explicacion"]:
        raise ValueError(f"{_NOMBRE_EJEMPLOS}: columnas {lector.fieldnames}")
    ejemplos = []
    for f in lector:
        if None in f or None in f.values():
            raise ValueError(f"{_NOMBRE_EJEMPLOS}, línea {lector.line_num}: "
                             "faltan o sobran campos")
        ejemplos.append(Ejemplo(f["pregunta"].strip(), f["sql"].strip() or None,
                                f["explicacion"].strip()))
    return tuple(ejemplos)


def _sistema(esquema_texto: str) -> str:
    reglas = "\n".join(f"- {regla}" for regla in REGLAS)
    return (
        "Traduces preguntas sobre gasto público español a SQL de PostgreSQL. Hay dos libros:"
        " concesiones (subvenciones, BDNS) y contratos (BOE, sección 5A), de enero y febrero"
        f" de 2025.\n\nReglas:\n{reglas}\n\nEsquema (relación — qué es una fila; columnas):\n"
        f"{esquema_texto}"
    )


def mensajes(esquema_texto: str, ejemplos, pregunta: str) -> list[Mensaje]:
    """El sistema, cada ejemplo como pregunta y respuesta, y la pregunta."""
    salida = [Mensaje("system", _sistema(esquema_texto))]
    for e in ejemplos:
        salida.append(Mensaje("user", e.pregunta))
        salida.append(Mensaje("assistant", json.dumps(
            {"sql": e.sql, "explicacion": e.explicacion}, ensure_ascii=False)))
    salida.append(Mensaje("user", pregunta))
    return salida


def reintento(crudo: str, error: str) -> list[Mensaje]:
    """Los dos mensajes que se añaden para el único reintento."""
    return [
        Mensaje("assistant", crudo),
        Mensaje("user", f"Esa respuesta falló: {error}. Corrígela y responde con el mismo JSON."),
    ]


def huella(esquema_texto: str, ejemplos) -> str:
    """Doce cifras hexadecimales del sha256 de lo que el modelo lee siempre."""
    h = hashlib.sha256(_sistema(esquema_texto).encode("utf-8"))
    for e in ejemplos:
        h.update(json.dumps([e.pregunta, e.sql, e.explicacion],
                            ensure_ascii=False).encode())
    return h.hexdigest()[:12]
