"""Registros de L0 puestos en cuarentena, para lo que lee la retención.

`cuarentena` guarda una referencia a la observación de L0, nunca una copia, así
que cada fila necesita su página. Ningún registro de aquí es de una persona
real."""

from datetime import date

from boe_agent.dominio.canonico import hash_canonico, serializar_canonico
from boe_agent.dominio.nif import extraer_nif
from boe_agent.parseo.concesiones import Concesion

from tests.apoyo.concesiones import F_UTE, concesiones_de

SOURCE_URL = "https://fixture/conciliacion"


#: Las coordenadas de L0 a las que apuntan las filas de cuarentena de
#: estos tests. Son las seis del grano de `l0_paginas` desde `0005`.
Q_VENTANA = "2025-11-03"
Q_FETCHED_AT = "2026-09-13T10:00:00+00:00"


def sembrar_l0(conn, registros: list[dict], *, ventana: str = Q_VENTANA) -> None:
    """Una página de L0 con `registros` dentro, serializada como la
    serializa el proyecto. `cuarentena_l0_paginas_fk` la exige, y la
    retención la lee de aquí: `cuarentena` guarda una **referencia** a la
    observación de L0, nunca una copia del registro."""
    contenido = serializar_canonico(registros)
    conn.execute(
        "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size, pagina, "
        "total_elements, fetched_at, contenido, content_hash, registros, "
        "registros_descartados, source_url, parser_version) "
        "VALUES ('bdns', 'concesiones/busqueda', %s, 10000, 0, %s, %s, %s, %s, "
        "%s, 0, %s, 'concesiones_l0/1')",
        (
            ventana,
            len(registros),
            Q_FETCHED_AT,
            contenido,
            hash_canonico(contenido),
            len(registros),
            SOURCE_URL,
        ),
    )


def cuarentenar_posicion(conn, posicion: int, *, ventana: str = Q_VENTANA, resuelta=None):
    conn.execute(
        "INSERT INTO cuarentena (fuente, endpoint, ventana, page_size, pagina, "
        "fetched_at, posicion, id_origen, invariante, detalle, parser_version, "
        "resuelta_en) VALUES ('bdns', 'concesiones/busqueda', %s, 10000, 0, %s, "
        "%s, NULL, 'valor_fuera_de_rango', 'asterisco no inicial en "
        "beneficiario', 'concesiones/1', %s)",
        (ventana, Q_FETCHED_AT, posicion, resuelta),
    )


def registro_l0(beneficiario: str, ayuda, id_persona: int) -> dict:
    """Un registro crudo de `concesiones/busqueda` con los tres campos que
    la retención lee. Ninguno es de una persona real."""
    registro = {
        "id": 900000 + id_persona,
        "beneficiario": beneficiario,
        "idPersona": id_persona,
        "fechaConcesion": Q_VENTANA,
    }
    if ayuda is not None:
        registro["ayudaEquivalente"] = ayuda
    return registro


#: Dos observaciones de la misma página de L0, para un registro que se
#: cuarentenó en las dos (la base de antes de B3 las dejaba abiertas).
Q_FETCHED_AT_NUEVA = "2026-10-01T10:00:00+00:00"


def sembrar_observacion(conn, registros: list[dict], *, fetched_at: str) -> None:
    """Como `sembrar_l0`, con la hora de la observación nombrada."""
    contenido = serializar_canonico(registros)
    conn.execute(
        "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size, pagina, "
        "total_elements, fetched_at, contenido, content_hash, registros, "
        "registros_descartados, source_url, parser_version) "
        "VALUES ('bdns', 'concesiones/busqueda', %s, 10000, 0, %s, %s, %s, %s, "
        "%s, 0, %s, 'concesiones_l0/1')",
        (Q_VENTANA, len(registros), fetched_at, contenido, hash_canonico(contenido),
         len(registros), SOURCE_URL),
    )


def cuarentenar_registro(conn, posicion: int, *, id_origen, fetched_at: str = Q_FETCHED_AT):
    conn.execute(
        "INSERT INTO cuarentena (fuente, endpoint, ventana, page_size, pagina, "
        "fetched_at, posicion, id_origen, invariante, detalle, parser_version) "
        "VALUES ('bdns', 'concesiones/busqueda', %s, 10000, 0, %s, %s, %s, "
        "'valor_fuera_de_rango', 'sintetico', 'concesiones/1')",
        (Q_VENTANA, fetched_at, posicion, id_origen),
    )


def vigente_de(registro: dict, **cambios) -> Concesion:
    """Una versión vigente del mismo registro (`id`), en su celda de la
    conciliación --su NIF, su `idPersona`, su día-- salvo lo que `cambios`
    mueva. La forma de la fila sale de una concesión real de la fixtura."""
    base = concesiones_de(F_UTE)[0]._replace(
        id=registro["id"],
        nif_beneficiario=extraer_nif(registro["beneficiario"]),
        beneficiario_raw=registro["beneficiario"],
        id_persona=registro["idPersona"],
        fecha_concesion=date.fromisoformat(Q_VENTANA),
        fecha_alta=date.fromisoformat(Q_VENTANA),
    )
    return base._replace(**cambios)
