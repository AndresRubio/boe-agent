"""El almacén versionado de contratos: L1 del BOE.

Hermano de `concesiones_versionadas` y con su misma disciplina --nada se
borra, una versión se cierra poniéndole `valid_to` y se añade la nueva-- pero
sobre otro grano: `(documento_id, lote)` en vez del `id` de BDNS.

**El camino sin cambios no emite ninguna escritura.** Si el `fila_hash` de lo
que se iba a escribir coincide con el de la versión viva, no se toca nada: ni
una fila nueva, ni `ingested_at`. Mover `ingested_at` diría que se volvió a
observar algo que no se volvió a mirar.
"""

from __future__ import annotations

import psycopg

from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.parseo.anuncios import Contrato, ContratoEnCuarentena

TABLA = "contrato"
TABLA_CUARENTENA = "contrato_cuarentena"

#: Las que puede violar **la fuente**: todas salen de lo que el anuncio
#: publica. Un importe de cero, un lote que no es un número o un nombre vacío
#: son anomalías del BOE, y la regla del proyecto ante una anomalía de la
#: fuente es anotarla y seguir, no abortar el día.
_CHECKS_DE_LA_FUENTE = frozenset({
    "contrato_importe_positivo",
    "contrato_lote_es_numerico",
    "contrato_adjudicatario_no_vacio",
    # Mismo origen y misma forma que `contrato_adjudicatario_no_vacio`: el
    # NIF sale del anuncio, y uno vacío es una anomalía del BOE, no un fallo
    # nuestro. `NULL` no es una anomalía --el BOE publica anuncios sin NIF--
    # y por eso la CHECK sólo prohíbe la cadena vacía.
    "contrato_nif_adjudicatario_no_vacio",
})

#: Las que sólo puede violar **este código**. Suben crudas, fuera de
#: `ErrorIngesta`, por el mismo motivo que en `paginas_redactadas`: el
#: `except ErrorIngesta` del conductor significa "la fuente devolvió algo
#: raro, anótalo y sigue", y un hash roto entrando por esa puerta se saltaría
#: el contrato mientras el proceso continúa con la función estropeada.
#:
#: `contrato_documento_es_un_anuncio` está aquí y no arriba porque `0009` ya
#: garantiza el prefijo de todo `documento_id` con `endpoint = 'anuncio'`: si
#: llega otro, lo hemos roto nosotros entre L0 y aquí.
_CHECKS_DE_ESTE_CODIGO = frozenset({
    "contrato_fila_hash_es_sha256_hex",
    "contrato_documento_es_un_anuncio",
    # `valid_from`/`valid_to` los pone este módulo con `now()`, igual que
    # `concesion_vigencia_coherente` en `concesiones_versionadas`.
    "contrato_vigencia_coherente",
    # No vienen de la fuente en absoluto: `source_url` lo pasa el conductor y
    # `parser_version` lo pone `_parser_version()`.
    "contrato_source_url_no_vacio",
    "contrato_parser_version_no_vacio",
})


class ContratoIncoherente(ErrorIngesta):
    """La fila incumple una restricción que la fuente puede violar."""


def _vigente(cur, documento_id: str, lote: str | None) -> str | None:
    cur.execute(
        f"SELECT fila_hash FROM {TABLA}"
        " WHERE documento_id = %s AND coalesce(lote, '-') = coalesce(%s, '-')"
        "   AND valid_to IS NULL",
        (documento_id, lote),
    )
    fila = cur.fetchone()
    return None if fila is None else fila[0]


def guardar_contrato(conn, contrato: Contrato, *, source_url: str) -> str:
    """Guarda un contrato y confirma. Devuelve `nuevo`/`sin_cambios`/`modificado`."""
    with conn.cursor() as cur:
        anterior = _vigente(cur, contrato.documento_id, contrato.lote)

    if anterior == contrato.fila_hash:
        # Cero escrituras. El rollback cierra la transacción de sólo lectura:
        # sin él, un llamante que no cierre la conexión la deja
        # idle-in-transaction durante todo un día de cuarenta y seis anuncios.
        conn.rollback()
        return "sin_cambios"

    try:
        with conn.cursor() as cur:
            if anterior is not None:
                cur.execute(
                    f"UPDATE {TABLA} SET valid_to = now()"
                    " WHERE documento_id = %s"
                    "   AND coalesce(lote, '-') = coalesce(%s, '-')"
                    "   AND valid_to IS NULL",
                    (contrato.documento_id, contrato.lote),
                )
            cur.execute(
                f"INSERT INTO {TABLA} (documento_id, lote, adjudicatario_raw,"
                " nif_adjudicatario, importe_adjudicacion,"
                " fila_hash, source_url, parser_version)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    contrato.documento_id, contrato.lote,
                    contrato.adjudicatario_raw, contrato.nif_adjudicatario,
                    contrato.importe_adjudicacion,
                    contrato.fila_hash, source_url, _parser_version(),
                ),
            )
        conn.commit()
    except psycopg.errors.CheckViolation as exc:
        conn.rollback()
        if exc.diag.constraint_name in _CHECKS_DE_LA_FUENTE:
            raise ContratoIncoherente(
                f"{contrato.documento_id} lote {contrato.lote}: "
                f"{exc.diag.constraint_name}"
            ) from exc
        raise
    except Exception:
        # Sin esto, una `UniqueViolation` deja la transacción abortada y toda
        # sentencia posterior falla con `InFailedSqlTransaction`: el conductor
        # emitiría cuarenta y cinco errores en cascada por un solo fallo.
        conn.rollback()
        raise

    return "nuevo" if anterior is None else "modificado"


def _parser_version() -> str:
    from boe_agent.parseo.anuncios import PARSER_VERSION

    return PARSER_VERSION


def poner_en_cuarentena(
    conn,
    cuarentena: ContratoEnCuarentena,
    *,
    fuente: str,
    endpoint: str,
    ventana: str,
    fetched_at,
) -> None:
    """Anota un anuncio que adjudica y no se entendió, y confirma."""
    import json

    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO {TABLA_CUARENTENA} (fuente, endpoint, ventana,"
            " documento_id, fetched_at, invariante, detalle, parcial,"
            " parser_version) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                fuente, endpoint, ventana, cuarentena.documento_id, fetched_at,
                cuarentena.invariante, cuarentena.detalle,
                json.dumps(cuarentena.parcial) if cuarentena.parcial else None,
                _parser_version(),
            ),
        )
    conn.commit()


def vigentes(conn, documento_id: str) -> list[tuple]:
    """Las versiones vivas de un anuncio, ordenadas por lote."""
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT documento_id, lote, adjudicatario_raw, nif_adjudicatario,"
            f" importe_adjudicacion FROM {TABLA}"
            " WHERE documento_id = %s AND valid_to IS NULL"
            " ORDER BY coalesce(lote, '-')",
            (documento_id,),
        )
        return cur.fetchall()


def cuarentena_pendiente(conn, ventana: str) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT documento_id, invariante, detalle FROM {TABLA_CUARENTENA}"
            " WHERE ventana = %s AND resuelta_en IS NULL ORDER BY documento_id",
            (ventana,),
        )
        return cur.fetchall()
