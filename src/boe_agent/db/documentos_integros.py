"""L0 para documentos enteros: una fila por documento traído.

Hermano de `paginas_redactadas`, con una diferencia que es la razón de que
sean dos tablas y no una: **aquí no corre ningún filtro en el borde**. En el
BOE se quedan todos los adjudicatarios, así que `contenido` son los bytes
exactos que mandó la fuente y repetir `source_url` devuelve exactamente lo
almacenado -- lo contrario de la divergencia declarada de `l0_paginas`.

Y el grano es otro: una página es un recorte de un universo declarado y
lleva `page_size`/`total_elements`; un documento es una cosa entera con
identificador propio y no lleva ninguno de los dos.
"""

import hashlib
from datetime import datetime

import psycopg

from boe_agent.dominio.errores import ErrorIngesta

#: Versiona el recorrido de la 5A y la convención de almacenamiento: lo que
#: cambiaría lo guardado a partir de bytes idénticos. No es una versión de
#: parser porque aquí no se parsea nada, y se dice para que no sea una
#: columna con un solo valor disfrazada de linaje.
PARSER_VERSION = "boe_documentos_l0/1"

FUENTE_BOE = "boe"
ENDPOINT_SUMARIO = "sumario"
ENDPOINT_ANUNCIO = "anuncio"

TABLA = "l0_documentos"

#: Las que puede violar **la fuente**: un identificador con otro año, o un
#: prefijo que no concuerda, llegan de lo que el sumario declare.
_CHECKS_DE_LA_FUENTE = frozenset({
    "l0_documentos_prefijo_concuerda_con_endpoint",
    "l0_documentos_anio_concuerda_con_ventana",
})

#: Las que sólo puede violar **este módulo**. Suben crudas, fuera de
#: `ErrorIngesta`, por la misma razón que en `paginas_redactadas`: el
#: `except ErrorIngesta` del conductor significa "la fuente devolvió algo
#: raro, anótalo y sigue", y un hash roto entrando por esa puerta se saltaría
#: el documento mientras el proceso continúa con la función estropeada.
_CHECKS_DE_ESTE_CODIGO = frozenset({
    "l0_documentos_hash_es_sha256_hex",
    "l0_documentos_contenido_no_vacio",
    "l0_documentos_endpoint_conocido",
    "l0_documentos_ventana_es_fecha_iso",
})


class DocumentoIncoherente(ErrorIngesta):
    """La fila que se iba a escribir incumple una restricción que la fuente
    puede violar."""


def hash_documento(contenido: str) -> str:
    """sha256 del documento tal y como se almacena."""
    return hashlib.sha256(contenido.encode("utf-8")).hexdigest()


def guardar_documento(
    conn,
    *,
    fuente: str,
    endpoint: str,
    ventana: str,
    documento_id: str,
    contenido: str,
    source_url: str,
) -> str:
    """Guarda un documento y confirma. Devuelve su estado:

    - `"nuevo"`: no había observación previa.
    - `"sin_cambios"`: la última observación coincide byte a byte. **No se
      emite ninguna escritura**, ni siquiera para tocar `fetched_at`.
    - `"modificado"`: el contenido cambió; se añade una observación y la
      anterior se conserva intacta.
    """
    nuevo_hash = hash_documento(contenido)

    with conn.cursor() as cur:
        cur.execute(
            f"SELECT content_hash FROM {TABLA}"
            " WHERE fuente = %s AND endpoint = %s AND ventana = %s"
            "   AND documento_id = %s"
            " ORDER BY fetched_at DESC LIMIT 1",
            (fuente, endpoint, ventana, documento_id),
        )
        ultima = cur.fetchone()

    if ultima is not None and ultima[0] == nuevo_hash:
        # Cero SQL. `ingested_at` no existe aquí, pero `fetched_at` sí, y
        # moverlo diría que se volvió a observar algo que no se volvió a
        # mirar.
        return "sin_cambios"

    try:
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO {TABLA} (fuente, endpoint, ventana, documento_id,"
                " contenido, content_hash, source_url, parser_version)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (fuente, endpoint, ventana, documento_id, contenido,
                 nuevo_hash, source_url, PARSER_VERSION),
            )
        conn.commit()
    except psycopg.errors.CheckViolation as exc:
        conn.rollback()
        if exc.diag.constraint_name in _CHECKS_DE_LA_FUENTE:
            raise DocumentoIncoherente(
                f"{documento_id}: {exc.diag.constraint_name}"
            ) from exc
        raise

    return "nuevo" if ultima is None else "modificado"


def documentos_de(
    conn,
    ventana: str,
    *,
    fuente: str = FUENTE_BOE,
    endpoint: str = ENDPOINT_ANUNCIO,
) -> set[str]:
    """Los identificadores almacenados para una ventana, por endpoint.

    `endpoint` por defecto es el de los anuncios, que es lo que todos sus
    llamantes pedían cuando esta función sólo sabía contestar eso. La unidad
    9 necesita además **el sumario**: preguntar si el día que el libro da por
    recogido tiene su sumario en L0 es lo único que puede desmentir al libro
    sin gastar red, y el orden de escritura de la unidad 7 --el sumario
    antes de recorrer nada-- es lo que hace que esa pregunta signifique algo.

    El parámetro está aquí y no en una consulta escrita por el conductor
    porque el nombre de la tabla y el de sus columnas son conocimiento de
    este módulo: una copia en `comandos/` es la guarda de carga que el
    crítico C1 encontró en `barrido._hay_observaciones`.
    """
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT DISTINCT documento_id FROM {TABLA}"
            " WHERE fuente = %s AND endpoint = %s AND ventana = %s",
            (fuente, endpoint, ventana),
        )
        return {f[0] for f in cur.fetchall()}


def ventanas_tocadas(conn, *, desde: datetime) -> list[str]:
    """Las ventanas del BOE con algún documento (sumario o anuncio) guardado
    en L0 desde `desde` (incluido), en orden. `desde` lleva zona.
    Transacción: del llamante. No sale a la red.

    Por qué basta `fetched_at`: `guardar_documento` no escribe nada si el
    documento es idéntico byte a byte a su última observación (diseño T1 §1.7
    y §2.10, DT1-11)."""
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT DISTINCT ventana FROM {TABLA} WHERE fuente = %s AND fetched_at >= %s",
            (FUENTE_BOE, desde),
        )
        return sorted(fila[0] for fila in cur.fetchall())


def anuncios_de(conn, ventana: str, *, fuente: str = FUENTE_BOE) -> list[tuple]:
    """La **última** observación de cada anuncio de una ventana.

    `(documento_id, contenido, source_url, fetched_at)`, ordenado por
    identificador. Añadido 2026-09-17 para la unidad 8: L0 guardaba documentos
    y no tenía por dónde leerlos, así que el conductor del parseo habría
    escrito su propio SELECT -- y con él su propia idea de qué observación es
    la vigente.

    **La última, no todas.** Una fila de L0 no se sustituye nunca, así que un
    documento corregido por la fuente tiene dos observaciones y las dos son
    válidas; proyectar las dos escribiría dos versiones de L1 en la misma
    pasada, la segunda pisando a la primera por nada. `DISTINCT ON` fija cuál
    es la vigente en un solo sitio.
    """
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT DISTINCT ON (documento_id)"
            f" documento_id, contenido, source_url, fetched_at FROM {TABLA}"
            " WHERE fuente = %s AND endpoint = %s AND ventana = %s"
            " ORDER BY documento_id, fetched_at DESC",
            (fuente, ENDPOINT_ANUNCIO, ventana),
        )
        return cur.fetchall()
