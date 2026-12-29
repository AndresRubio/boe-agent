"""Lo que comparten las pruebas del almacén versionado de L1 y de su
cuarentena: los registros reales de la fixture y las llamadas con sus
argumentos de costumbre."""

import copy
from collections.abc import Collection, Mapping
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from boe_agent.db import concesiones_versionadas
from boe_agent.db.concesiones_versionadas import ProcedenciaL0, guardar_concesiones
from boe_agent.db.cuarentena import poner_en_cuarentena
from boe_agent.db.paginas_redactadas import hash_canonico, serializar_canonico
from boe_agent.fuentes.bdns import es_persona_fisica
from boe_agent.parseo.concesiones import PARSER_VERSION, Concesion

from tests.apoyo.concesiones import cargar

VENTANA = "2026-09-03"
OTRA_VENTANA = "2026-09-04"
SOURCE_URL = (
    "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda"
    "?fechaDesde=03%2F09%2F2026&fechaHasta=03%2F09%2F2026&pageSize=200&page=0"
)

#: Las coordenadas de la página de L0 que las filas de cuarentena de estos
#: tests referencian. `cuarentena` tiene una FOREIGN KEY de seis columnas
#: contra `l0_paginas_grano`, así que una fila de cuarentena sin su página
#: en L0 la rechaza la base de datos.
FETCHED_AT = "2026-09-03T12:00:00+00:00"

#: El instante de observación en L0 que estos tests dan a cada registro cuando
#: lo que se prueba no es cuál es más nuevo (`procedencia_por_id` es
#: obligatorio desde RV-3, diseño B6 §2.4).
INSTANTE_L0 = datetime(2026, 9, 3, 12, tzinfo=timezone.utc)


def organizaciones(n: int | None = None) -> list[dict]:
    """Los registros de organización del fixture, copiados en profundidad.

    Copia porque varios tests mutan el crudo para simular una corrección de
    la fuente, y el fixture se carga una vez por llamada pero los
    diccionarios anidados se compartirían.

    El predicado es `es_persona_fisica`, el real de `fuentes.bdns`, no una
    reimplementación (mismo criterio que `test_parseo_concesiones.py`)."""
    registros = cargar("concesiones_2026-09-03.json")["registros"]
    organizaciones = [r for r in registros if not es_persona_fisica(r)]
    return copy.deepcopy(organizaciones if n is None else organizaciones[:n])


class Recolector:
    """El `cuarentenar` de los tests: recoge los `Rechazo` en una lista.

    En producción el callback escribe una fila de `cuarentena` con las
    coordenadas L0 que sólo el conductor tiene; aquí basta con poder
    afirmar **qué** se le entregó y **cuántas veces**, que es la propiedad
    que el argumento obligatorio existe para sostener."""

    def __init__(self):
        self.recibidos: list[concesiones_versionadas.Rechazo] = []

    def __call__(self, rechazo: concesiones_versionadas.Rechazo) -> None:
        self.recibidos.append(rechazo)


def guardar(
    conn,
    concesiones: list[Concesion],
    *,
    ventana: str = VENTANA,
    cuarentenar=None,
    ids_cuarentenados: Collection[int] = (),
    lapidas_consentidas: int = 0,
    procedencia_por_id: Mapping[int, ProcedenciaL0] | None = None,
) -> dict:
    return guardar_concesiones(
        conn,
        ventana=ventana,
        concesiones=concesiones,
        procedencia_por_id=(
            {c.id: ProcedenciaL0(SOURCE_URL, INSTANTE_L0) for c in concesiones}
            if procedencia_por_id is None
            else procedencia_por_id
        ),
        cuarentenar=Recolector() if cuarentenar is None else cuarentenar,
        ids_cuarentenados=ids_cuarentenados,
        lapidas_consentidas=lapidas_consentidas,
    )


def rehashear_fila(concesion: Concesion) -> Concesion:
    """Recalcula `fila_hash` sobre los valores normalizados de la propia
    fila -- exactamente lo que hace el parser al final de `parsear`.

    Sirve para fabricar el caso `reparseada`: mismos bytes crudos (mismo
    `content_hash`), otros valores normalizados. Que esta función reproduce
    de verdad el hash del parser no se promete, se comprueba:
    `test_el_rehasheo_de_los_tests_reproduce_el_del_parser`. Sin esa
    comprobación, un `fila_hash` inventado haría pasar el test de
    `reparseada` aunque el parser hasheara otra cosa."""
    valores = {
        campo: getattr(concesion, campo)
        for campo in Concesion._fields
        if campo not in ("content_hash", "fila_hash")
    }
    hasheables = {
        clave: str(valor) if isinstance(valor, (Decimal, date)) else valor
        for clave, valor in valores.items()
    }
    return concesion._replace(
        fila_hash=hash_canonico(serializar_canonico([hasheables]))
    )


def filas_de_concesion(conn, id_: int | None = None) -> list[dict]:
    """Todas las versiones de `concesion`, en orden estable.

    Trae `version_id` e `ingested_at` a propósito: son las dos columnas que
    el camino `sin_cambios` no puede mover, y compararlas es lo que
    distingue "no escribió nada" de "reescribió lo mismo"."""
    columnas = (
        "version_id",
        "id",
        "cod_concesion",
        "importe",
        "nivel1",
        "content_hash",
        "fila_hash",
        "valid_from",
        "valid_to",
        "ingested_at",
        "parser_version",
    )
    with conn.cursor() as cur:
        consulta = f"SELECT {', '.join(columnas)} FROM concesion"
        parametros: tuple = ()
        if id_ is not None:
            consulta += " WHERE id = %s"
            parametros = (id_,)
        consulta += " ORDER BY id, version_id"
        cur.execute(consulta, parametros)
        return [dict(zip(columnas, fila, strict=True)) for fila in cur.fetchall()]


# --- cuarentena --------------------------------------------------------------


def insertar_l0_pagina(conn, *, pagina: int = 0, page_size: int = 200) -> None:
    """La página de L0 a la que apuntan las filas de cuarentena de estos
    tests. `cuarentena_l0_paginas_fk` la exige."""
    conn.execute(
        "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size, pagina, "
        "total_elements, fetched_at, contenido, content_hash, registros, "
        "registros_descartados, source_url, parser_version) "
        "VALUES ('bdns', 'concesiones/busqueda', %s, %s, %s, 1, %s, '[]', %s, "
        "1, 0, %s, 'concesiones_l0/1') "
        "ON CONFLICT ON CONSTRAINT l0_paginas_grano DO NOTHING",
        (VENTANA, page_size, pagina, FETCHED_AT, "c" * 64, SOURCE_URL),
    )


def cuarentenar(conn, **overrides) -> str:
    """`poner_en_cuarentena` con una fila válida, cambiada por `overrides`."""
    # `dict[str, Any]`: los valores van tal cual a `poner_en_cuarentena`,
    # mezclados con `overrides`, que a propósito admite cualquier campo.
    argumentos: dict[str, Any] = {
        "fuente": "bdns",
        "endpoint": "concesiones/busqueda",
        "ventana": VENTANA,
        "page_size": 200,
        "pagina": 0,
        "fetched_at": FETCHED_AT,
        "posicion": 0,
        "id_origen": 156987168,
        "invariante": "instrumento_desconocido",
        "detalle": "instrumento='UN TEXTO QUE NO EMPAREJA'",
        "parcial": None,
        "parser_version": PARSER_VERSION,
    }
    argumentos.update(overrides)
    return poner_en_cuarentena(conn, **argumentos)


def version_por_id(conn) -> dict[int, int]:
    """`id -> version_id` de las filas vigentes. Es lo que ata la
    granularidad "per record, not per page": si al corregir un registro
    cambiara el `version_id` de otro, es que se reescribió la ventana
    entera."""
    return {f["id"]: f["version_id"] for f in filas_de_concesion(conn) if f["valid_to"] is None}


REPARTO_CERO = {
    "nuevas": 0,
    "sin_cambios": 0,
    "corregidas": 0,
    "reparseadas": 0,
    "desplazadas": 0,
    "lapidas": 0,
    # La sexta clave del reparto, añadida en la ronda de arreglo 1: las
    # filas que el esquema no admite y que por tanto no se escriben. Ver
    # `concesiones_versionadas.Rechazo` y `TestRechazoDeFilasInescribibles`.
    "rechazos": [],
    "ids_desplazados": set(),
}


def reparto_esperado(**cambios) -> dict:
    return {**REPARTO_CERO, **cambios}


# --- el espejo de la máscara: C-1 -------------------------------------------

#: El valor exacto que la revisión usó como contraejemplo (C-1, a): una
#: organización cuyo nombre lleva un asterisco que **no** está al
#: principio. Pasa el filtro de alcance (`startswith("*")`), el parser
#: devuelve una `Concesion` válida, y `concesion_beneficiario_no_enmascarado`
#: (`NOT LIKE '%*%'`) la rechaza.
ORG_CON_ASTERISCO = "J44511038 ASOCIACION ESTRELLA * DEL MAR"
#: El patrón de enmascarado de verdad: el asterisco al principio.
PERSONA_ENMASCARADA = "***7919** PERSONA SINTETICA 001"
