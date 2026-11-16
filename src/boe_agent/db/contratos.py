"""El almacén versionado de contratos: L1 del BOE.

Hermano de `concesiones_versionadas` y con su misma disciplina --nada se
borra, una versión se cierra poniéndole `valid_to` y se añade la nueva-- pero
sobre otro grano: `(documento_id, lote, clave del adjudicatario)` en vez del
`id` de BDNS. La clave la define `0029` (`clave_adjudicatario`) y aquí sólo
se la llama (S9c): un lote de un acuerdo marco tiene varios adjudicatarios, y
con el grano de `0010`, `(documento_id, lote)`, cada uno cerraba al anterior.

**El camino sin cambios no emite ninguna escritura.** Si el `fila_hash` de lo
que se iba a escribir coincide con el de la versión viva, no se toca nada: ni
una fila nueva, ni `ingested_at`. Mover `ingested_at` diría que se volvió a
observar algo que no se volvió a mirar.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import NamedTuple

import psycopg

from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.parseo.anuncios import Contrato, ContratoEnCuarentena

TABLA = "contrato"
TABLA_CUARENTENA = "contrato_cuarentena"

#: La clave del adjudicatario de una fila de `contrato`, **llamada** y no
#: definida: la función es de `0029` y es la misma que lleva
#: `contrato_vigente_unico`. Escribir aquí el `CASE` sería una segunda
#: definición de quién es el mismo adjudicatario, capaz de discrepar de la del
#: índice en silencio -- y entonces `_vigente` buscaría una fila y el índice
#: chocaría con otra.
CLAVE_DE_LA_FILA = "clave_adjudicatario(nif_adjudicatario, adjudicatario_raw)"

#: Las filas vigentes de un anuncio con la misma clave que un `Contrato`: el
#: grano entero de `contrato_vigente_unico`, en el orden de sus parámetros
#: `(documento_id, lote, nif, nombre)`.
_MISMO_GRANO = (
    "documento_id = %s AND coalesce(lote, '-') = coalesce(%s, '-')"
    f" AND {CLAVE_DE_LA_FILA} = clave_adjudicatario(%s::text, %s::text)"
    " AND valid_to IS NULL"
)

#: El grano de `contrato_cuarentena`, **nombrado una sola vez**: es la UNIQUE
#: que declara `0010` y la que `poner_en_cuarentena` cita en su `ON CONFLICT`.
#: Escribir aquí la lista de columnas otra vez sería una segunda definición
#: capaz de discrepar en silencio de la del esquema, que es exactamente el
#: defecto que este módulo tenía: la migración decidía una cosa y un `SELECT`
#: de Python decidía otra.
RESTRICCION_GRANO_CUARENTENA = "contrato_cuarentena_grano"

#: Los tres desenlaces de `poner_en_cuarentena`, y **los tres significan lo
#: mismo al volver**: hay una fila pendiente para este grano. Se distinguen
#: por lo que hizo falta para dejarla, y uno de los tres es un hecho del que
#: informar.
#:
#: - `CUARENTENA_NUEVA`: no había fila para este grano y se escribió.
#: - `CUARENTENA_REPLAY`: ya había una y seguía pendiente. Cero escrituras.
#: - `CUARENTENA_REABIERTA`: había una y estaba **resuelta**; el mismo grano
#:   se ha vuelto a romper y la fila vuelve a estar pendiente.
#:
#: En un solo sitio y no escritos a mano en cada llamante, por el motivo de
#: `_CONTADOR` en `concesiones_versionadas`: con el literal repetido, un cuarto
#: caso futuro se cuenta sobre una rama que nadie mira.
CUARENTENA_NUEVA = "nueva"
CUARENTENA_REPLAY = "replay"
CUARENTENA_REABIERTA = "reabierta"
DESENLACES_DE_CUARENTENA = (
    CUARENTENA_NUEVA, CUARENTENA_REPLAY, CUARENTENA_REABIERTA,
)

#: Los cuatro desenlaces de `guardar_contrato`, en un solo sitio por el mismo
#: motivo que `DESENLACES_DE_CUARENTENA`.
#:
#: `CONTRATO_REPARSEADO` (S6b, 2026-09-25) es el hermano de
#: `concesiones_versionadas.ESTADO_REPARSEADA`: la fila cambia porque cambió
#: el parser, no porque el BOE publicara otra cosa. Sin él, subir
#: `PARSER_VERSION` escribía una versión nueva de cada contrato vigente
#: llamada `modificado`, y la historia no distinguía una corrección de la
#: fuente de un arreglo nuestro.
CONTRATO_NUEVO = "nuevo"
CONTRATO_SIN_CAMBIOS = "sin_cambios"
CONTRATO_MODIFICADO = "modificado"
CONTRATO_REPARSEADO = "reparseado"

#: Lo que se le añade al `detalle` al reabrir una fila. Va en el texto que el
#: operador lee --no en una columna-- porque `0010` no tiene ninguna donde
#: quepa la fecha de resolución que se está borrando, y porque el parte de la
#: tercera guarda imprime `detalle`: una reapertura que sólo constara en el
#: esquema no llegaría a quien tiene que mirarla. **No se acumula**: cada
#: reapertura reconstruye el `detalle` desde el de hoy (`EXCLUDED.detalle`),
#: no desde el ya anotado, así que diez ciclos dejan una nota y no diez.
NOTA_DE_REAPERTURA = (
    " [reabierta: este anuncio ya se había resuelto y el mismo grano ha "
    "vuelto a romperse; resuelta_en anterior: "
)

#: Las que puede violar **la fuente**: todas salen de lo que el anuncio
#: publica. Un importe negativo, un lote que no es un número o un nombre vacío
#: son anomalías del BOE, y la regla del proyecto ante una anomalía de la
#: fuente es anotarla y seguir, no abortar el día. Un importe de 0,00 ya no
#: lo es: el BOE lo publica para acuerdos marco, concesiones y servicios sin
#: coste, y `0028` (S9b) lo admite; la guarda que queda es
#: `contrato_importe_no_negativo`.
_CHECKS_DE_LA_FUENTE = frozenset({
    "contrato_importe_no_negativo",
    "contrato_lote_es_numerico",
    "contrato_adjudicatario_no_vacio",
    # Mismo origen y misma forma que `contrato_adjudicatario_no_vacio`: el
    # NIF sale del anuncio, y uno vacío es una anomalía del BOE, no un fallo
    # nuestro. `NULL` no es una anomalía --el BOE publica anuncios sin NIF--
    # y por eso la CHECK sólo prohíbe la cadena vacía.
    "contrato_nif_adjudicatario_no_vacio",
    # Las cinco columnas del comprador (`0013`): salen del mismo anuncio
    # que `adjudicatario_raw`, así que una vacía es la misma anomalía del
    # BOE y no un fallo nuestro. `NULL` es legítimo -- el bloque «1. Poder
    # adjudicador» es opcional en la plantilla (diseño S7 §1.2) -- y por
    # eso las CHECK sólo prohíben la cadena vacía.
    "contrato_nif_organo_no_vacio",
    "contrato_organo_raw_no_vacio",
    "contrato_nuts_organo_no_vacio",
    "contrato_departamento_codigo_no_vacio",
    "contrato_departamento_raw_no_vacio",
    # Las cuatro de `0026` (S6b): el procedimiento y el tipo de contrato
    # salen del `<analisis>` del anuncio, así que uno vacío es una anomalía
    # del BOE y no un fallo nuestro. `NULL` es legítimo -- la fuente escribe
    # `codigo=""` cuando no da procedimiento, y el parser lo vuelve `None`.
    "contrato_procedimiento_codigo_no_vacio",
    "contrato_procedimiento_raw_no_vacio",
    "contrato_tipo_contrato_codigo_no_vacio",
    "contrato_tipo_contrato_raw_no_vacio",
    # `0034` (A2): el texto de `<materias_cpv>` es lo que el anuncio publicó,
    # como `procedimiento_raw`, así que uno vacío es una anomalía del BOE. Sus
    # códigos y `es_pyme`, no: van abajo.
    "contrato_cpv_raw_no_vacio",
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
    # Las dos de `0034` que no son un texto publicado sino algo que el parser
    # deduce: los códigos, de las líneas de `<materias_cpv>`, y `es_pyme`, de
    # que la frase esté. El parser no da nunca una tupla vacía (sin códigos
    # legibles da `None`) ni `False` (la fuente no publica un no, diseño
    # A2+A3 DA3-1), así que una fila que los traiga es un parser roto, y una
    # cuarentena del anuncio lo escondería mientras sigue roto en todos.
    "contrato_cpv_codigos_no_vacio",
    "contrato_es_pyme_solo_si",
})


class ContratoIncoherente(ErrorIngesta):
    """La fila incumple una restricción que la fuente puede violar.

    Lleva `documento_id`, `lote` y `restriccion` como atributos, no sólo en el
    texto. Por qué: el conductor (`comandos/proyeccion_boe.py`) pone en
    cuarentena el anuncio entero con un `detalle` que nombra cada lote rechazado
    y su restricción, y sacarlos del mensaje o de `__cause__.diag` ataría ese
    `detalle` al formato de un `str` o a la forma de una excepción de psycopg.
    El mensaje no cambia: `{documento_id} lote {lote}: {restriccion}`."""

    def __init__(self, documento_id: str, lote: str | None, restriccion: str):
        super().__init__(f"{documento_id} lote {lote}: {restriccion}")
        self.documento_id = documento_id
        self.lote = lote
        self.restriccion = restriccion


def _grano(contrato: Contrato) -> tuple:
    """Los parámetros de `_MISMO_GRANO` para `contrato`."""
    return (
        contrato.documento_id, contrato.lote,
        contrato.nif_adjudicatario, contrato.adjudicatario_raw,
    )


def _vigente(cur, contrato: Contrato) -> tuple[str, datetime] | None:
    """`(fila_hash, valid_from)` de la versión viva del grano de `contrato`
    --anuncio, lote y clave del adjudicatario--, o `None` si no hay.

    Por qué el grano entero y no `(documento_id, lote)`: un lote puede tener
    varios adjudicatarios, y buscar sólo por lote encontraba la fila de otro
    adjudicatario y la cerraba (S9c, diseño §1)."""
    cur.execute(
        f"SELECT fila_hash, valid_from FROM {TABLA} WHERE {_MISMO_GRANO}",
        _grano(contrato),
    )
    return cur.fetchone()


def guardar_contrato(
    conn, contrato: Contrato, *, source_url: str, fetched_at: datetime
) -> str:
    """Guarda un contrato y confirma. Devuelve uno de los cuatro `CONTRATO_*`.

    `fetched_at` es el de la observación de `l0_documentos` cuyos bytes
    produjeron `contrato`. Frente a la versión viva de su grano
    `(documento_id, lote, clave del adjudicatario)`:

    - no hay versión viva -> `nuevo`;
    - mismo `fila_hash` -> `sin_cambios`, y cero escrituras;
    - otro `fila_hash`, y esos bytes ya estaban en L0 cuando se escribió la
      viva (`fetched_at <= valid_from`) -> `reparseado`: la fuente no cambió,
      cambió el parser. Normalmente con otro `PARSER_VERSION`; si la versión
      es la misma, el parser cambió sin subirla -- un defecto nuestro, que
      sigue sin ser una corrección del BOE;
    - otro `fila_hash` y bytes observados después -> `modificado`: el BOE
      publicó otra cosa. Si además cambió el parser, manda la corrección, la
      afirmación más fuerte, igual que en `concesiones_versionadas`.

    `reparseado` y `modificado` escriben lo mismo: cierran la viva y añaden
    la nueva. Sólo cambia cómo se cuentan.

    Un adjudicatario que cambia de clave (sólo nombre -> NIF, una errata
    corregida en un nombre sin NIF, un NIF que pierde la máscara) es otro
    grano: sale `nuevo`, y la fila de la clave vieja la cierra
    `cerrar_ausentes`, no esta función.

    Por qué la fecha y no un hash de los bytes: `contrato` no tiene
    `content_hash` (`0010`), y añadirlo sería una columna fuera del conjunto
    cerrado que la decisión 16 vigila y que S6b amplió en cuatro nombres, no
    cinco (A2+A3 lo amplió en otros tres, ninguno `content_hash`). La fecha
    basta porque `proyeccion_boe` proyecta siempre la ÚLTIMA observación de
    cada anuncio (`documentos_integros.anuncios_de`) y L0 sólo
    añade una observación cuando los bytes cambian
    (`documentos_integros.guardar_documento`): si la de hoy ya existía al
    escribirse la viva, la viva salió de estos mismos bytes. Las dos marcas
    las pone el reloj de la base (`now()`).

    Límites. La fecha juzga los bytes del anuncio, no los de esta fila: toda
    observación nueva de L0 que no cambió el `fila_hash` de esta fila (la
    corrección de un lote hermano, o bytes que el parser ignora, como
    `<documento fecha_actualizacion>`) deja viejo el `valid_from` de esta
    fila, y una subida posterior del parser la etiqueta `modificado`. Eso
    sólo infla `modificado`. Nunca esconde una corrección, siempre que la
    recogida y la proyección del mismo día no corran a la vez: las dos
    marcas son el `now()` del comienzo de su transacción, y
    `documentos_integros.anuncios_de` lee los bytes al empezar la pasada.

    `fetched_at` tiene que llevar zona horaria: sin ella, o si es `None`,
    se lanza `ValueError` antes de escribir nada."""
    if fetched_at is None or fetched_at.utcoffset() is None:
        raise ValueError(
            f"{contrato.documento_id} lote {contrato.lote}: fetched_at sin zona"
            f" horaria ({fetched_at!r}); tiene que ser el timestamptz de L0"
        )
    with conn.cursor() as cur:
        anterior = _vigente(cur, contrato)

    if anterior is not None and anterior[0] == contrato.fila_hash:
        # Cero escrituras. El rollback cierra la transacción de sólo lectura:
        # sin él, un llamante que no cierre la conexión la deja
        # idle-in-transaction durante todo un día de cuarenta y seis anuncios.
        conn.rollback()
        return CONTRATO_SIN_CAMBIOS

    try:
        with conn.cursor() as cur:
            if anterior is not None:
                cur.execute(
                    f"UPDATE {TABLA} SET valid_to = now() WHERE {_MISMO_GRANO}",
                    _grano(contrato),
                )
            cur.execute(
                f"INSERT INTO {TABLA} (documento_id, lote, adjudicatario_raw,"
                " nif_adjudicatario, importe_adjudicacion,"
                " nif_organo, organo_raw, nuts_organo,"
                " departamento_codigo, departamento_raw,"
                " procedimiento_codigo, procedimiento_raw,"
                " tipo_contrato_codigo, tipo_contrato_raw,"
                " cpv_codigos, cpv_raw, es_pyme,"
                " fila_hash, source_url, parser_version)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
                " %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    contrato.documento_id, contrato.lote,
                    contrato.adjudicatario_raw, contrato.nif_adjudicatario,
                    contrato.importe_adjudicacion,
                    contrato.nif_organo, contrato.organo_raw,
                    contrato.nuts_organo, contrato.departamento_codigo,
                    contrato.departamento_raw,
                    contrato.procedimiento_codigo, contrato.procedimiento_raw,
                    contrato.tipo_contrato_codigo, contrato.tipo_contrato_raw,
                    # Una lista: psycopg la manda como array; una tupla, como
                    # registro, y `text[]` no la admite.
                    None if contrato.cpv_codigos is None else list(contrato.cpv_codigos),
                    contrato.cpv_raw, contrato.es_pyme,
                    contrato.fila_hash, source_url, _parser_version(),
                ),
            )
        conn.commit()
    except psycopg.errors.CheckViolation as exc:
        conn.rollback()
        if exc.diag.constraint_name in _CHECKS_DE_LA_FUENTE:
            raise ContratoIncoherente(
                contrato.documento_id, contrato.lote, exc.diag.constraint_name
            ) from exc
        raise
    except Exception:
        # Sin esto, una `UniqueViolation` deja la transacción abortada y toda
        # sentencia posterior falla con `InFailedSqlTransaction`: el conductor
        # emitiría cuarenta y cinco errores en cascada por un solo fallo.
        conn.rollback()
        raise

    if anterior is None:
        return CONTRATO_NUEVO
    return CONTRATO_REPARSEADO if fetched_at <= anterior[1] else CONTRATO_MODIFICADO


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
) -> str:
    """Anota un anuncio que adjudica y no se entendió, y confirma. Devuelve
    cuál de los tres desenlaces de `DESENLACES_DE_CUARENTENA` ocurrió, y **al
    volver hay siempre una fila pendiente para ese grano**: eso es lo que
    significan los tres, y es la única razón por la que el conductor puede
    contar un anuncio como "en cuarentena".

    **Idempotente sobre la misma observación y el mismo parser**, y no es un
    lujo: la unidad 9 proyecta rangos y un rango tiene que poder volver a
    correrse (L0 guarda los bytes, reproyectar cuesta segundos). Sin esa
    propiedad, cada pasada sobre una ventana que sigue rota **añadía una fila
    más**: tres corridas de un mes con un anuncio ilegible dejaban tres filas
    pendientes del mismo `documento_id`, y el parte que las nombra --la
    tercera guarda de la unidad 9, la que habla pase lo que pase-- lo nombraba
    tres veces. Un operador leyendo "3 en cuarentena" contaría tres anuncios
    rotos donde hay uno.

    **El grano lo declara `0010` y no este fichero.** Es la UNIQUE
    `contrato_cuarentena_grano` --`(fuente, endpoint, ventana, documento_id,
    fetched_at, parser_version)`, con `parser_version` dentro a propósito: un
    parser nuevo que sigue sin entender el anuncio es un hecho distinto y
    merece su fila-- y aquí se la **nombra**, no se la copia: el `ON CONFLICT
    ON CONSTRAINT` la cita por su nombre, así que no hay una segunda lista de
    columnas que pueda discrepar de la del esquema. Que la decidiera un
    `SELECT` de Python mientras la migración declaraba otra cosa es el defecto
    que esta función tenía: las dos respondían distinto al anuncio que se
    arregló y volvió a romperse.

    **Una fila resuelta que se vuelve a romper se REABRE**, y es el tercer
    desenlace. `contrato_cuarentena_grano` no incluye `resuelta_en`, así que
    esa rotura choca con la fila vieja; el `DO UPDATE` le devuelve
    `resuelta_en = NULL` con el invariante, el detalle y el parcial de hoy, y
    le deja en el `detalle` una nota que dice **desde cuándo se la creía
    arreglada**, para que reabrir no borre en silencio que una vez se resolvió.
    La alternativa cómoda --`DO NOTHING`-- está medida en la unidad 4
    (Critical 2 de `0007`, el mismo grano): se tragaba la fila entera,
    `cuarentenados=289` con `cuarentena_pendiente=0`. Aquí saldría peor,
    porque `cuarentena_pendiente` filtra por `resuelta_en IS NULL` y el
    anuncio roto **desaparecería del parte**.

    El `SELECT` de la primera sentencia **no decide nada**: es un atajo que
    sólo puede ahorrar trabajo. Si encuentra la fila pendiente, esta función
    termina sin una sola escritura ni un valor quemado de la secuencia que da
    los `id` --lo que un día estable con cuarentenas crónicas gastaría en cada
    replay--. Si no la encuentra, la decisión la toma el motor en una sola
    sentencia, sin ventana de carrera: inserta si no había fila, reabre si la
    había resuelta, y no hace nada si entre medias alguien dejó una pendiente.
    `xmax = 0` es cómo se le pregunta al motor cuál de las dos ramas corrió --
    en una fila recién insertada el `xmax` de la versión visible es 0 y en una
    actualizada lleva el `xid` de esta transacción--; se le pregunta a él en
    vez de deducirlo del `SELECT`, que puede haber quedado obsoleto."""
    version = _parser_version()
    grano = (
        fuente, endpoint, ventana, cuarentena.documento_id, fetched_at, version,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT 1 FROM {TABLA_CUARENTENA}"
                " WHERE fuente = %s AND endpoint = %s AND ventana = %s"
                "   AND documento_id = %s AND fetched_at = %s AND parser_version = %s"
                "   AND resuelta_en IS NULL",
                grano,
            )
            if cur.fetchone() is not None:
                # Cero escrituras. El rollback cierra la transacción de sólo
                # lectura: mismo motivo que el camino `sin_cambios` de
                # `guardar_contrato`.
                conn.rollback()
                return CUARENTENA_REPLAY

            cur.execute(
                f"INSERT INTO {TABLA_CUARENTENA} (fuente, endpoint, ventana,"
                " documento_id, fetched_at, invariante, detalle, parcial,"
                " parser_version) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                f" ON CONFLICT ON CONSTRAINT {RESTRICCION_GRANO_CUARENTENA}"
                " DO UPDATE SET resuelta_en = NULL,"
                "   invariante = EXCLUDED.invariante,"
                "   parcial = EXCLUDED.parcial,"
                "   detalle = EXCLUDED.detalle || %s ||"
                f"     {TABLA_CUARENTENA}.resuelta_en || ']'"
                f" WHERE {TABLA_CUARENTENA}.resuelta_en IS NOT NULL"
                " RETURNING (xmax = 0)",
                (
                    fuente, endpoint, ventana, cuarentena.documento_id,
                    fetched_at, cuarentena.invariante, cuarentena.detalle,
                    json.dumps(cuarentena.parcial) if cuarentena.parcial else None,
                    version, NOTA_DE_REAPERTURA,
                ),
            )
            fila = cur.fetchone()
        if fila is None:
            # La fila existe y está pendiente: entre el `SELECT` y el `INSERT`
            # alguien la dejó así. El desenlace es un replay, que es lo que de
            # verdad ha pasado, y no hay nada que confirmar.
            conn.rollback()
            return CUARENTENA_REPLAY
    except Exception:
        # Mismo motivo que en `guardar_contrato`: sin este rollback, una
        # violación deja la transacción abortada y las cuarentenas siguientes
        # del mismo día fallan en cascada con `InFailedSqlTransaction`, que no
        # dice nada de lo que pasó de verdad.
        conn.rollback()
        raise

    conn.commit()
    (insertada,) = fila
    return CUARENTENA_NUEVA if insertada else CUARENTENA_REABIERTA


def marcar_cuarentena_resuelta(conn, *, ventana: str, documento_id: str) -> int:
    """Cierra las cuarentenas pendientes de un anuncio y confirma. Devuelve
    cuántas cerró.

    **Se llama sólo cuando esta pasada ha escrito de verdad los contratos de
    ese anuncio**, nunca porque su `id` esté vigente -- el proxy que la
    unidad 4 midió mintiendo para BDNS. Aquí el grano lo hace fácil y hay que
    decir por qué: la cuarentena del BOE se ancla al `documento_id`, que es el
    documento entero, así que "este anuncio se ha escrito" y "la fila que lo
    señalaba ya no describe el presente" son la misma afirmación. En BDNS no lo
    son, porque allí la coordenada es `(pagina, posicion)` de un recorte que se
    repagina.

    **Y cuando esta pasada lo ha leído como uno que no adjudica**: una
    modalidad de `parseo/anuncios.py::MODALIDADES_SIN_ADJUDICACION` (RV-2).
    La fila decía que una formalización no se
    entendía, y ya no hay formalización. Esa rama cierra antes los contratos
    vigentes del anuncio (`cerrar_ausentes` sin claves, R-9), así que no queda
    nada escrito de él que la fila tuviera que seguir señalando.

    Sin esto, `contrato_cuarentena.resuelta_en` no lo escribía **nadie**: la
    columna existía desde `0010` y el índice parcial
    `contrato_cuarentena_pendiente` filtraba por ella, así que la lista de
    pendientes sólo crecía. El parte de la unidad 9 seguiría nombrando un
    anuncio arreglado hace tres corridas, que es informar de un hecho falso
    justo en la guarda que existe para informar.

    **Su clave es más gruesa que el grano de la cuarentena**, y de ahí sale el
    único camino por el que hoy se llega a una reapertura. Cierra por
    `(ventana, documento_id)`, sin `fetched_at` ni `parser_version`, porque lo
    que ha dejado de ser cierto es "este anuncio no se entiende" y eso no
    depende de con qué versión se dijo. La consecuencia: una pasada con el
    parser B cierra la fila que dejó el parser A, y una pasada posterior con A
    --volver a un `checkout` anterior, revertir el bump de `PARSER_VERSION`--
    vuelve a romper ese mismo grano, que ahora está resuelto, y
    `poner_en_cuarentena` lo reabre. No hace falta que el parser cambie de
    comportamiento: basta con que vuelva una versión que ya escribió aquí."""
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE {TABLA_CUARENTENA} SET resuelta_en = now()"
            " WHERE ventana = %s AND documento_id = %s AND resuelta_en IS NULL",
            (ventana, documento_id),
        )
        cerradas = cur.rowcount
    conn.commit()
    return cerradas


def vigentes(conn, documento_id: str) -> list[tuple]:
    """Las versiones vivas de un anuncio, ordenadas por lote y, dentro del
    lote, por la clave del adjudicatario (`COLLATE "C"`).

    Por qué la clave también: con varios adjudicatarios por lote, ordenar sólo
    por lote deja el orden de los de un mismo lote al azar del plan."""
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT documento_id, lote, adjudicatario_raw, nif_adjudicatario,"
            f" importe_adjudicacion FROM {TABLA}"
            " WHERE documento_id = %s AND valid_to IS NULL"
            f" ORDER BY coalesce(lote, '-'), {CLAVE_DE_LA_FILA} COLLATE \"C\"",
            (documento_id,),
        )
        return cur.fetchall()


def claves(conn, contratos: Sequence[Contrato]) -> list[tuple[str | None, str]]:
    """`(lote, clave del adjudicatario)` de cada contrato, en su orden. Sólo
    lee, y cierra la transacción de lectura.

    Por qué se le pregunta a la base: la clave la define `0029`
    (`clave_adjudicatario`) y es la del índice. Calcularla aquí sería una
    segunda definición; el conductor la necesita **antes** de escribir, para
    la guarda de claves repetidas, y después, para `cerrar_ausentes`.

    `lote` va tal cual, `None` incluido: en Python `None == None`, así que
    comparar pares no necesita el `coalesce` que el SQL sí necesita."""
    if not contratos:
        return []
    with conn.cursor() as cur:
        cur.execute(
            "SELECT t.lote, clave_adjudicatario(t.nif, t.nombre)"
            " FROM unnest(%s::text[], %s::text[], %s::text[])"
            "      WITH ORDINALITY AS t(lote, nif, nombre, orden)"
            " ORDER BY t.orden",
            (
                [c.lote for c in contratos],
                [c.nif_adjudicatario for c in contratos],
                [c.adjudicatario_raw for c in contratos],
            ),
        )
        filas = [tuple(f) for f in cur.fetchall()]
    conn.rollback()
    return filas


def cerrar_ausentes(
    conn,
    documento_id: str,
    claves_leidas: Iterable[tuple[str | None, str]],
    *,
    lotes_rechazados: Iterable[str | None] = (),
) -> list[tuple[str | None, str]]:
    """Cierra las filas vigentes de `documento_id` que la última lectura del
    anuncio ya no trae, **lote a lote**, y confirma. Devuelve los
    `(lote, clave)` cerrados, en orden de lote y clave.

    `claves_leidas` son las de `claves()` sobre lo que el parser devolvió.
    Frente a ellas, una fila vigente se cierra si su `(lote, clave)` no está,
    salvo que su lote esté en `lotes_rechazados`:

    - en un lote que sigue en el anuncio, las claves que faltan se cierran;
    - un lote que ya no aparece cierra todas sus filas, así que sin ninguna
      clave leída se cierra todo lo vigente del anuncio: es lo que pide el
      conductor cuando el anuncio se lee como uno que no adjudica (R-9);
    - **un lote con una fila rechazada (S9b) no se toca**: una fila que la
      base no admitió no es una fila ausente, y su lote no se puede juzgar.

    Cerrar es el `SET valid_to = now()` de siempre; nada se borra.

    **Lee antes de escribir**, y sin nada que cerrar no manda el `UPDATE`:
    una reproyección limpia no emite una sola escritura (la disciplina de
    `guardar_contrato`, y el rollback cierra la lectura por su mismo motivo).

    Por qué hace falta: antes de S9c nada cerraba un contrato sin
    sustituirlo, así que un adjudicatario que una corrección del BOE quitaba
    se quedaba vigente para siempre y `registros retirados` sólo podía valer
    0. Con el grano nuevo es además el único camino por el que se cierra la
    fila de una clave que cambió."""
    leidas = set(claves_leidas)
    intocables = set(lotes_rechazados)
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT lote, {CLAVE_DE_LA_FILA} FROM {TABLA}"
            " WHERE documento_id = %s AND valid_to IS NULL"
            f" ORDER BY coalesce(lote, '-'), {CLAVE_DE_LA_FILA} COLLATE \"C\"",
            (documento_id,),
        )
        vigentes_ahora = [tuple(f) for f in cur.fetchall()]

    ausentes = [
        (lote, clave) for lote, clave in vigentes_ahora
        if lote not in intocables and (lote, clave) not in leidas
    ]
    if not ausentes:
        # Cero escrituras: mismo motivo que el camino `sin_cambios`.
        conn.rollback()
        return []

    try:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE {TABLA} SET valid_to = now()"
                " WHERE documento_id = %s AND valid_to IS NULL"
                f"   AND (coalesce(lote, '-'), {CLAVE_DE_LA_FILA}) IN ("
                "     SELECT coalesce(t.lote, '-'), t.clave"
                "       FROM unnest(%s::text[], %s::text[]) AS t(lote, clave))",
                (
                    documento_id,
                    [lote for lote, _ in ausentes],
                    [clave for _, clave in ausentes],
                ),
            )
        conn.commit()
    except Exception:
        # Mismo motivo que en `guardar_contrato`: una transacción abortada
        # tiraría en cascada todo lo que viniera detrás.
        conn.rollback()
        raise
    return ausentes


def cuarentena_pendiente(conn, ventana: str) -> list[tuple]:
    """Los anuncios con cuarentena pendiente en `ventana`, UNO por
    `documento_id`: `(documento_id, invariante, detalle)` de su fila más
    reciente, ordenados por identificador. Sólo lee.

    Por qué uno y no una fila por fila: `contrato_cuarentena_grano` lleva
    `parser_version`, así que un anuncio que dos versiones del parser no
    entienden tiene dos filas pendientes, y las dos se conservan -- son la
    historia, y nada aquí las cierra. Pero el parte nombra anuncios rotos, y
    nombrar el mismo dos veces es contar dos donde hay uno (S6b, §7;
    decisión del controlador del 2026-09-25: se arregla en lo que se informa,
    no en los datos). La más reciente (`id DESC`) es la de la versión que
    corrió la última, y su `detalle` es el de hoy."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT ON (documento_id) documento_id, invariante, detalle"
            f" FROM {TABLA_CUARENTENA}"
            " WHERE ventana = %s AND resuelta_en IS NULL"
            " ORDER BY documento_id, id DESC",
            (ventana,),
        )
        return cur.fetchall()


class CausaAbierta(NamedTuple):
    """Una causa de cuarentena con filas abiertas: su `invariante`, cuántas
    filas siguen abiertas, la primera vez que se vio (entre todas sus filas,
    resueltas incluidas) y si esa primera vez es posterior al `desde` que se
    preguntó."""

    invariante: str
    abiertas: int
    primera_deteccion: datetime
    nueva: bool


def causas_abiertas(conn: psycopg.Connection, *, desde: datetime) -> list[CausaAbierta]:
    """Las filas abiertas de `contrato_cuarentena` agrupadas por `invariante`,
    en orden. `nueva` es que la causa se vio por primera vez en `desde` o
    después. `desde` lleva zona. Transacción: del llamante. No escribe ni
    sale a la red.

    Por qué el `detalle` no entra en el grupo: el de un anuncio del BOE es una
    frase que puede llevar un identificador (cinco de seis distintos en 5433
    traían un NIF, diseño §1.11), y agrupar por él haría de cada fila su
    propia causa. Por qué la primera vez entre todas las filas y no sólo las
    abiertas: una causa vista, resuelta y vuelta no es nueva. Por qué se
    ordena en Python: `ORDER BY` depende de la colación de la base."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT invariante, "
            "       count(*) FILTER (WHERE resuelta_en IS NULL), "
            "       min(detectada_en) "
            f"FROM {TABLA_CUARENTENA} GROUP BY invariante "
            "HAVING count(*) FILTER (WHERE resuelta_en IS NULL) > 0"
        )
        filas = cur.fetchall()
    return sorted(
        CausaAbierta(invariante, abiertas, primera, primera >= desde)
        for invariante, abiertas, primera in filas
    )
