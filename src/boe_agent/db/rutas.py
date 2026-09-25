"""La ruta de concesión de cada convocatoria, guardada (unidad P5b).

Capa `db/`: recibe una conexión abierta, lee los títulos de `concesion`,
los clasifica con `boe_agent.dominio.clasificador_ruta` y escribe
`ruta_convocatoria`. No abre ni cierra la conexión, **no confirma** y no
sale a la red: clasifica títulos, nada más.

Invariantes:
- Una fila por `(id_convocatoria, version)`; nunca `DELETE` ni `TRUNCATE`.
- Una fila que no cambia no se escribe: ni `INSERT` ni `UPDATE`, así que su
  `xmin` y su `clasificado_en` no se mueven.
- La fila de una convocatoria que ya no tiene concesiones vigentes se queda
  (`retenidas`); no se sirve porque las vistas de `0027` parten de las
  concesiones vigentes.
- Con varios títulos vigentes en una convocatoria, se clasifica el de la
  versión más reciente (`valid_from DESC, version_id DESC`) y se cuentan.

Spec: `docs/superpowers/specs/2026-09-25-unidad-p5b-ruta-design.md`
(DP5b-1, DP5b-5, DP5b-6).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import NamedTuple

import psycopg

from boe_agent.db.entidades import Cuota
from boe_agent.dominio.clasificador_ruta import METODO, VERSION, Clasificacion, clasificar

#: La población de `con_varios_titulos`; la misma frase que la compañera
#: `convocatoria sin ruta clasificada` de `v_cobertura` (`0027`).
POBLACION = "convocatorias con concesiones vigentes"

#: Por convocatoria con concesiones vigentes: el título de la versión más
#: reciente y cuántos títulos distintos tiene vigentes.
CONSULTA_TITULOS = (
    "SELECT id_convocatoria,"
    " (array_agg(convocatoria ORDER BY valid_from DESC, version_id DESC))[1],"
    " count(DISTINCT convocatoria)"
    " FROM concesion WHERE valid_to IS NULL"
    " GROUP BY id_convocatoria ORDER BY id_convocatoria"
)

CONSULTA_EXISTENTES = (
    "SELECT id_convocatoria, clase, regla, metodo FROM ruta_convocatoria WHERE version = %s"
)

#: Sólo recibe filas nuevas o cambiadas: el `DO UPDATE` es una fila cuya
#: clasificación `(clase, regla, metodo)` cambió, no una reescritura de todo;
#: un título que cambia y se clasifica igual no llega aquí.
ESCRITURA = (
    "INSERT INTO ruta_convocatoria (id_convocatoria, version, clase, regla, metodo)"
    " VALUES (%s, %s, %s, %s, %s)"
    " ON CONFLICT (id_convocatoria, version) DO UPDATE"
    " SET clase = EXCLUDED.clase, regla = EXCLUDED.regla,"
    " metodo = EXCLUDED.metodo, clasificado_en = now()"
)


class ResultadoRutas(NamedTuple):
    """Lo que hizo una pasada. No lleva ningún reparto por clase.

    Por qué: la horquilla se imprime en `metricas`, al lado de su error
    medido; un reparto aquí sería la cuota suelta que el dueño descartó."""

    version: str
    convocatorias_vigentes: int
    nuevas: int
    cambiadas: int
    sin_cambios: int
    retenidas: int
    con_varios_titulos: Cuota


def clasificar_rutas(
    conn: psycopg.Connection,
    *,
    clasificar: Callable[[str], Clasificacion] = clasificar,
    version: str = VERSION,
    metodo: str = METODO,
) -> ResultadoRutas:
    """Clasifica el título de cada convocatoria con concesiones vigentes y
    escribe en `ruta_convocatoria` las filas de `version` nuevas o cambiadas.
    Transacción: del llamante, que confirma. No sale a la red.

    Una fila existente se reescribe cuando cambia la clasificación de su
    título vigente, `(clase, regla, metodo)`, y no cuando cambia el título:
    un título nuevo que se clasifica igual no la toca. Por eso
    `clasificado_en` dice cuándo cambió la clasificación por última vez.

    `clasificar`, `version` y `metodo` se inyectan sólo en los tests (dos
    versiones que conviven); el punto de entrada usa los de `regex-v1`.

    Por qué se lee lo que ya hay antes de escribir: una fila que no cambia
    no debe recibir ni un `UPDATE` -- la regla de la casa para lo que no
    cambia, y lo que hace que correr el comando dos veces sea inocuo."""
    with conn.cursor() as cur:
        cur.execute(CONSULTA_TITULOS)
        titulos = cur.fetchall()
        cur.execute(CONSULTA_EXISTENTES, (version,))
        existentes = {fila[0]: tuple(fila[1:]) for fila in cur.fetchall()}

    nuevas = cambiadas = 0
    escribir = []
    for id_convocatoria, titulo, _ in titulos:
        decision = clasificar(titulo)
        fila = (decision.clase, decision.regla, metodo)
        anterior = existentes.get(id_convocatoria)
        if anterior == fila:
            continue
        if anterior is None:
            nuevas += 1
        else:
            cambiadas += 1
        escribir.append((id_convocatoria, version, *fila))
    if escribir:
        with conn.cursor() as cur:
            cur.executemany(ESCRITURA, escribir)

    vigentes = {fila[0] for fila in titulos}
    return ResultadoRutas(
        version=version,
        convocatorias_vigentes=len(titulos),
        nuevas=nuevas,
        cambiadas=cambiadas,
        sin_cambios=len(titulos) - nuevas - cambiadas,
        retenidas=sum(1 for i in existentes if i not in vigentes),
        con_varios_titulos=Cuota(sum(1 for f in titulos if f[2] > 1), len(titulos), POBLACION),
    )
