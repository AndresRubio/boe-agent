"""Qué libros leyó la consulta de una respuesta (diseño de la demo §5.1, 7).

Tres capas: una columna `libro` en el resultado, las relaciones nombradas en
el texto y, si el texto no nombra ninguna, las tablas base del plan. El
resultado es la unión de la columna con lo que diga el texto o, en su defecto,
el plan: la columna nunca estrecha lo que la consulta leyó. El plan solo se
equivoca en los dos sentidos: `v_cobertura` lee tablas de los dos libros
aunque se filtre por uno, y una función en la lista del SELECT no aparece en
él (medido en 5433, 2026-10-02).

`LIBRO_DE` se escribe aquí y no se importa de `comandos.metricas` porque
`pregunta/` no importa `comandos/`; un test exige que coincidan, con una sola
excepción: `v_metrica_solapamiento` cuenta aquí como los dos libros.
"""

import re
from collections.abc import Callable

from boe_agent.pregunta import lexico

CONCESIONES = "concesiones"
CONTRATOS = "contratos"
_C = frozenset({CONCESIONES})
_K = frozenset({CONTRATOS})

LIBRO_DE: dict[str, frozenset[str]] = {
    # Las vistas de métricas, como `comandos.metricas.LIBROS`.
    "v_metrica_concentracion_convocante": _C,
    "v_metrica_dependencia_beneficiario": _C,
    "v_metrica_pares_repetidos": _C,
    "v_metrica_composicion": _C | _K,
    "v_metrica_fin_de_mes": _C,
    "v_metrica_concentracion_organo": _K,
    # De `0035`: las lee sólo la página `/metricas`, no el chat; van aquí
    # porque el test pide `LIBRO_DE` igual a `comandos.metricas.LIBROS`.
    "v_metrica_concentracion_organo_top3": _K,
    "v_metrica_dependencia_adjudicatario": _K,
    "v_metrica_pares_organo_adjudicatario": _K,
    # Cruza los dos libros, aunque su columna `libro` diga `contratos` en todas
    # las filas (97 en 5433): `libros_leidos` la trata aparte, sin mirar la columna.
    "v_metrica_solapamiento": _C | _K,
    "v_metrica_procedimiento": _K,
    # De `0039`: como las de `0035`, sólo de `/metricas`.
    "v_metrica_cpv": _K,
    "v_metrica_pyme": _K,
    "v_metrica_ruta": _C,
    # Las demás vistas.
    "v_adjudicacion": _K,
    # El chat lee aquí el día de un anuncio; `l0_documentos` sigue más abajo
    # porque el plan de esta vista la nombra.
    "v_anuncio_publicado": _K,
    "v_concesion_rollup": _C,
    "v_retraso_publicacion": _C,
    "v_ruta_convocatoria": _C,
    "v_ventanas_barridas": _C,
    # Las tablas base, también las que sólo ve el plan.
    "concesion": _C, "cuarentena": _C, "entidad": _C, "entidad_nombre": _C,
    "convocante": _C, "convocante_grafia": _C, "ruta_convocatoria": _C,
    "l0_paginas": _C, "conteos_dia": _C,
    "actividades": _C, "beneficiarios": _C, "finalidades": _C,
    "instrumentos": _C,
    "objetivos": _C, "regiones": _C, "reglamentos": _C, "sectores": _C,
    "contrato": _K, "contrato_cuarentena": _K, "organo": _K,
    "organo_grafia": _K,
    "l0_documentos": _K, "observaciones_boe": _K,
    # Las búsquedas.
    "buscar_entidades": _C, "buscar_convocantes": _C,
    "buscar_convocatorias": _C,
    "buscar_organos": _K, "buscar_adjudicatarios": _K,
}

_IDENTIFICADOR = re.compile(r"[a-z_][a-z0-9_]*")
# Un solo recorrido de izquierda a derecha, para que un `--` dentro de un
# literal no se lea como comentario, ni una comilla dentro de un comentario
# como literal, ni un `libro = '…'` comentado o dentro de un literal como
# filtro: el filtro sólo cuenta donde el recorrido lo encuentra fuera de ambos.
# Un identificador entre comillas también es un trozo, y su nombre cuenta.
_TROZOS = re.compile(
    r"(?P<filtro>\b(?i:libro)\s*=\s*'(?P<libro>concesiones|contratos)'(?!'))"
    rf"|(?P<nombre>{lexico.ENTRE_COMILLAS})|{lexico.CADENA}|{lexico.COMENTARIO}",
    re.S,
)
# Lo que hace que un `libro = '…'` deje de filtrar a un solo libro.
_NEGACION = re.compile(r"<>|!=|\bnot\b|\bor\b")


def por_columna(columnas, filas) -> frozenset[str] | None:
    """Los valores de la columna `libro`, si la hay, hay filas y todos son
    libros. Si algún valor no es texto (una lista de un array de Postgres, un
    dict de un jsonb), no es un libro y no se puede ni agrupar: `None`."""
    if "libro" not in columnas or not filas:
        return None
    i = list(columnas).index("libro")
    if not all(isinstance(fila[i], str) for fila in filas):
        return None
    valores = frozenset(fila[i] for fila in filas)
    return valores if valores <= (_C | _K) else None


def _nombres(sql: str) -> set[str]:
    """Los identificadores de `sql`, en minúsculas, sin literales ni
    comentarios."""
    limpio = _TROZOS.sub(lambda m: m[0] if m["filtro"] or m["nombre"] else " ", sql)
    return set(_IDENTIFICADOR.findall(limpio.lower()))


def por_nombres(sql: str) -> frozenset[str] | None:
    """Los libros de las relaciones y funciones que el texto nombra, sin
    contar literales ni comentarios. Una CTE o un alias que se llame como una
    tabla cuenta: el error va hacia más libros. Hacia menos sólo puede ir tras
    una de las dos formas que `lexico` no sigue.
    `v_cobertura` cuenta como un libro sólo si el texto la filtra con
    `libro = '…'` por uno solo, fuera de literales y comentarios, y no tiene
    `<>`, `!=`, `not` ni `or`; si no, como los dos."""
    citados = {m["libro"] for m in _TROZOS.finditer(sql) if m["filtro"]}
    nombres = _nombres(sql)
    libros: set[str] = set()
    for nombre in nombres & LIBRO_DE.keys():
        libros |= LIBRO_DE[nombre]
    if "v_cobertura" in nombres:
        uno = len(citados) == 1 and not _NEGACION.search(sql.lower())
        libros |= citados if uno else (_C | _K)
    return frozenset(libros) or None


def por_plan(plan) -> frozenset[str]:
    """Los libros de cada `Relation Name` y `Function Name` de un plan
    `EXPLAIN (FORMAT JSON)`, recorrido entero."""
    libros: set[str] = set()

    def recorrer(nodo):
        if isinstance(nodo, dict):
            for clave in ("Relation Name", "Function Name"):
                if nodo.get(clave) in LIBRO_DE:
                    libros.update(LIBRO_DE[nodo[clave]])
            for valor in nodo.values():
                recorrer(valor)
        elif isinstance(nodo, list):
            for valor in nodo:
                recorrer(valor)

    recorrer(plan)
    return frozenset(libros)


def libros_leidos(columnas, filas, sql: str,
                  plan: Callable[[], object]) -> frozenset[str]:
    """La unión de la columna `libro` y de lo que el texto nombra (o, si no
    nombra nada, lo que lee el plan); `plan()` sólo se llama si el texto no
    nombra ninguna relación. Si el texto nombra `v_metrica_solapamiento`, los
    dos libros sin más.

    La unión, porque la columna la escribe la consulta: una consulta puede
    decir `'concesiones' AS libro` sobre una cifra que suma los dos libros, o
    traer una vista de contratos con un total de concesiones al lado. La
    columna nunca estrecha lo que el texto o el plan leen; el error va hacia
    más libros, no hacia menos.

    Coste conocido: `v_metrica_composicion` cuenta como los dos libros y sólo
    `v_cobertura` tiene la regla del filtro `libro = '…'`, así que una consulta
    de composición filtrada a un libro lleva el aviso de los dos. Extenderle
    la regla de `v_cobertura` es decisión del dueño, a costa de que el texto
    pueda estrechar los libros otra vez con un filtro falseable
    (`WHERE (libro = 'concesiones') <= true` pasa `_NEGACION`).

    El solapamiento va aparte porque esa vista lee los dos libros pero su
    columna `libro` dice `contratos` en todas las filas."""
    if "v_metrica_solapamiento" in _nombres(sql):
        return _C | _K
    return (por_columna(columnas, filas) or frozenset()) | (
        por_nombres(sql) or por_plan(plan())
    )
