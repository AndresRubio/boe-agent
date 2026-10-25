"""Puntuar un modelo en las preguntas de la demo (diseño de la demo §6).

Capa `pregunta/`. Las preguntas, la normalización de SQL con la que se
comprueba que ninguna pregunta repite la plantilla de un ejemplo del prompt
(lo que se puntúa no se le enseñó al puntuado: la regla de P5) y la
comparación del resultado de una respuesta con el de la referencia (§6).

Cada pregunta puede llevar además una consulta prohibida (`sql_prohibida`):
una columna de la respuesta igual a una columna suya la hace fallar. Es el
modo de decir que sumar dos libros que nunca se suman no es una respuesta
aunque dé también las dos cifras (chat C1 a C8, C1).

Una respuesta con filas cuyo SQL apila los dos libros con `UNION`
(`revision.junta_libros`) lleva `libros_en_una_columna`. La marca sólo informa:
el acierto no cambia, porque la regla de texto también marca un `UNION` que no
mezcla nada (p10, 2026-10-25, que la suma prohibida no vio).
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

from boe_agent.pregunta import revision
from boe_agent.pregunta.flujo import Respuesta

_PAQUETE_DATOS = "boe_agent.datos"
_NOMBRE = "preguntas_demo.csv"
_COLUMNAS = ["id", "tramo", "pregunta", "sql_referencia", "orden", "decimales", "notas",
             "sql_prohibida"]
#: `inedito`: el tramo escrito aparte, antes de tocar el prompt, que se puntúa una vez.
#: `inedito2`: el de la segunda ronda del prompt (C9), escrito igual, porque `inedito` ya
#: se puntuó.
#: `inedito3`: el de la medida ciega de C12, escrito por un agente que no vio el prompt, la
#: revisión del SQL ni las preguntas de antes.
#: `inedito4`: la segunda medida ciega, escrita igual y más grande (veinticinco preguntas),
#: para medir qué contestan las páginas (C13) y juzgar otro modelo (C14).
TRAMOS = ("desarrollo", "reservado", "inedito", "inedito2", "inedito3", "inedito4")


@dataclass(frozen=True)
class Pregunta:
    id: str
    tramo: str
    pregunta: str
    sql_referencia: str | None
    orden: bool
    decimales: int
    notas: str
    sql_prohibida: str | None = None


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
        if f["tramo"] not in TRAMOS or f["orden"] not in ("sí", "no"):
            raise ValueError(f"{_NOMBRE}: {f['id']}: tramo u orden fuera de la forma")
        referencia = f["sql_referencia"].strip() or None
        prohibida = f["sql_prohibida"].strip() or None
        if prohibida is not None and referencia is None:
            raise ValueError(f"{_NOMBRE}: {f['id']}: una pregunta sin referencia no lleva"
                             " consulta prohibida")
        preguntas.append(Pregunta(f["id"], f["tramo"], f["pregunta"].strip(), referencia,
                                  f["orden"] == "sí", int(f["decimales"]), f["notas"].strip(),
                                  prohibida))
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


def _columnas(filas, decimales: int) -> list[Counter]:
    """Cada columna de `filas` como multiconjunto de valores cuantizados."""
    normales = [tuple(_normal(v, decimales) for v in fila) for fila in filas]
    ancho = len(normales[0]) if normales else 0
    return [Counter(f[i] for f in normales) for i in range(ancho)]


def columna_de_la_suma_prohibida(candidata, prohibida, *, decimales: int) -> bool:
    """`True` si alguna columna de `candidata` es, como multiconjunto de valores
    cuantizados, alguna columna de `prohibida`; sin filas en uno de los dos no
    hay columnas que repetir. Pura."""
    vistas = _columnas(prohibida, decimales)
    return any(c == v for c in _columnas(candidata, decimales) for v in vistas)


def comprobar_prohibida(referencia, prohibida, *, decimales: int) -> None:
    """Lanza `ValueError` si una columna de `prohibida` es una de `referencia`:
    la regla fallaría respuestas buenas, y es la pregunta la que está mal."""
    if columna_de_la_suma_prohibida(referencia, prohibida, decimales=decimales):
        raise ValueError("una columna de la consulta prohibida es una columna de la referencia")


@dataclass(frozen=True)
class Puntuacion:
    pregunta: Pregunta
    respuesta: Respuesta
    acierto: bool
    primer_intento: bool
    suma_prohibida: bool = False
    libros_en_una_columna: bool = False


def puntuar(pregunta: Pregunta, respuesta: Respuesta,
            leer: Callable[[str], list[tuple]]) -> Puntuacion:
    """Una pregunta sin referencia acierta sólo con `sin_sql`; una con
    referencia, sólo con filas que `coincide` con las suyas, leídas las dos
    enteras por `leer`, y sin ninguna columna igual a una de la consulta
    prohibida de la pregunta, si la tiene (se lee la última, tras la
    candidata; `suma_prohibida` dice que fue ella la que la hizo fallar).
    `libros_en_una_columna` dice que las filas salieron de un `UNION` de los
    dos libros, con referencia o sin ella, y no cambia el acierto.

    Lanza `ValueError` si una columna prohibida es una de la referencia."""
    suma_prohibida = False
    if pregunta.sql_referencia is None:
        acierto = respuesta.resultado == "sin_sql"
    elif respuesta.resultado != "filas":
        acierto = False
    else:
        assert respuesta.sql is not None  # una respuesta con filas lleva siempre su SQL (`flujo`)
        referencia = leer(pregunta.sql_referencia)
        candidata = leer(respuesta.sql)
        acierto = coincide(referencia, candidata,
                           orden=pregunta.orden, decimales=pregunta.decimales)
        if pregunta.sql_prohibida is not None:
            prohibida = leer(pregunta.sql_prohibida)
            comprobar_prohibida(referencia, prohibida, decimales=pregunta.decimales)
            if columna_de_la_suma_prohibida(candidata, prohibida, decimales=pregunta.decimales):
                acierto, suma_prohibida = False, True
    en_una_columna = (respuesta.resultado == "filas" and respuesta.sql is not None
                      and revision.junta_libros(respuesta.sql))
    return Puntuacion(pregunta, respuesta, acierto, acierto and respuesta.intento == 1,
                      suma_prohibida, en_una_columna)


def linea_de_abstencion(puntuaciones) -> str:
    """Cuántas preguntas sin referencia se contestaron `sql: null` y cuántas con
    SQL, y cuántas con referencia se contestaron `sql: null`. Sólo describe: no
    puntúa (chat C1 a C8, C6). Pura."""
    sin = [p for p in puntuaciones if p.pregunta.sql_referencia is None]
    con = [p for p in puntuaciones if p.pregunta.sql_referencia is not None]
    sin_sql = sum(p.respuesta.resultado == "sin_sql" for p in sin)
    return (f"abstención: sin referencia y sin SQL {sin_sql}/{len(sin)}"
            f" · sin referencia y con SQL {len(sin) - sin_sql}/{len(sin)}"
            f" · con referencia y sin SQL {sum(p.respuesta.resultado == 'sin_sql' for p in con)}"
            f"/{len(con)}")
