"""El libro de conteos de BDNS: una fila por cada sonda de un día.

Capa `db/`. Es un registro de observaciones, no una caché de la verdad:
**este módulo no compara nada** -- decidir si un día cambió es del barrido
(`comandos/barrido.py`).

Invariantes:
- La línea base de "¿cambió este día?" es `paginas_redactadas.cobertura()`,
  nunca un conteo de esta tabla.
- `total_elements` y `error` son mutuamente excluyentes; `error_accion`
  describe lo que falló DESPUÉS de la sonda y convive con un conteo.
- Un 0 no se guarda nunca como conteo: un día vacío es `ACCION_VACIA`.
- Transacción: del llamante, también cuando se lanza.

Spec: `docs/superpowers/specs/ingestion/07-layers.md`.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import NamedTuple

import psycopg
from psycopg import sql

from boe_agent.db.paginas_redactadas import FUENTE_BDNS
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.fuentes import bdns

#: Pública: el modo de sólo lectura de `barrido` comprueba que la tabla
#: existe sin crearla, y para eso hay que nombrarla desde fuera.
TABLA = "conteos_dia"

#: El conjunto cerrado de `accion`, el mismo que exige el CHECK
#: `conteos_dia_accion_valida`. Se expone para que el barrido no repita las
#: cinco cadenas a mano ni pueda divergir de lo que la base acepta.
ACCION_INGERIDA = "ingerida"
ACCION_REPAGINADA = "repaginada"
ACCION_SIN_CAMBIOS = "sin_cambios"
ACCION_VACIA = "vacia"
ACCION_FALLO = "fallo"

ACCIONES = frozenset(
    {ACCION_INGERIDA, ACCION_REPAGINADA, ACCION_SIN_CAMBIOS, ACCION_VACIA, ACCION_FALLO}
)

#: Las acciones que cuentan como una observación COMPLETA del día: la sonda
#: coincidió con un recorte de L0 que cuadra (`sin_cambios`) o un recorrido lo dejó
#: cuadrado (`repaginada`, `ingerida`). Un `fallo` no escribió nada o no terminó y
#: `vacia` no trae total. La única definición: de ella salen lo que confirma una
#: merma (`comandos/proyeccion.py`) y lo que caduca el 0 que aceptó una persona
#: (`db/mermas.py`, diseño B6 §2.2 y §2.3).
ACCIONES_COMPLETAS = frozenset({ACCION_INGERIDA, ACCION_REPAGINADA, ACCION_SIN_CAMBIOS})

#: Lo que cuenta como VERIFICACIÓN para `ventanas_no_verificadas_desde`:
#: todo salvo `ACCION_FALLO`. `ACCION_VACIA` cuenta -- un día confirmado
#: vacío es un hecho comprobado, no una comprobación pendiente.
_ACCIONES_QUE_VERIFICAN = ACCIONES - {ACCION_FALLO}

#: Las CHECK que describen una **anomalía de la fuente**: `total_elements`
#: llega tal cual lo devolvió `bdns.contar_concesiones`, así que un valor no
#: positivo es algo que dijo la fuente, no un bug. Se traducen a
#: `ObservacionIncoherente`.
_CHECKS_DE_LA_FUENTE = frozenset(
    {
        "conteos_dia_total_elements_positivo",
    }
)

#: Las que sólo pueden saltar por un **fallo de quien llama**: qué columnas
#: rellenar, qué `accion` usar y en qué formato va la `ventana` lo decide
#: siempre nuestro código, nunca la fuente. Suben crudas, fuera de
#: `ErrorIngesta`: no son algo de lo que informar, sino algo que arreglar.
_CHECKS_DE_ESTE_CODIGO = frozenset(
    {
        "conteos_dia_conteo_xor_error",
        "conteos_dia_accion_valida",
        "conteos_dia_accion_coherente",
        "conteos_dia_ventana_es_iso",
        "conteos_dia_error_no_vacio",
        "conteos_dia_error_accion_no_vacio",
    }
)


class ObservacionIncoherente(ErrorIngesta):
    """La observación que se iba a escribir incumple una restricción de
    `conteos_dia` que describe una anomalía de la fuente.

    Hoy sólo cubre `conteos_dia_total_elements_positivo`: un `total_elements`
    a cero o negativo.

    Por qué: es la versión estructural de "un 0 nunca se guarda como conteo"
    --un día genuinamente vacío es `ACCION_VACIA`--, y por eso lo impide la
    base y no un `if` que alguien podría olvidar. No se traduce toda violación
    de CHECK, sólo ésta: el resto describe una llamada mal construida."""


def registrar_observacion(
    conn: psycopg.Connection,
    *,
    ventana: str,
    accion: str,
    total_elements: int | None = None,
    error: str | None = None,
    error_accion: str | None = None,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
    observado_en: datetime | None = None,
) -> None:
    """Escribe una fila en el libro: se sondeó `ventana` y esto se decidió hacer.

    `total_elements` / `error` describen la SONDA (`pageSize=1`) y son
    mutuamente excluyentes. `error_accion` es distinto -- describe por qué falló
    lo que se hizo DESPUÉS de la sonda -- y por eso convive con un
    `total_elements` no nulo. `accion` tiene que estar en `ACCIONES` y ser
    coherente con ese par; las tres reglas las impone la base y no se repiten
    aquí en Python.

    `observado_en` es para pruebas y para un re-barrido que quiera un instante
    común a toda la pasada; si no se pasa lo resuelve `now()`, que en Postgres
    es el instante en que arrancó la transacción y no el del INSERT: quien mida
    latencias con esta columna estaría midiendo otra cosa.

    Lanza `ObservacionIncoherente` si `total_elements` no es positivo; cualquier
    otra violación sube cruda. `ValueError` si `conn.autocommit` es True.

    Transacción: del llamante, también cuando se lanza. No sale a la red.

    Por qué: tras una `ObservacionIncoherente` la conexión queda en
    `InFailedSqlTransaction`, así que registrar el `ACCION_FALLO` que describe
    el rechazo en esa misma transacción no escribe nada y el día con la anomalía
    se quedaría sin constancia ninguna."""
    if conn.autocommit:
        raise ValueError(
            "registrar_observacion necesita una conexión con "
            "autocommit=False: la transacción es responsabilidad de quien "
            "llama, y con autocommit=True no hay ninguna que controlar"
        )

    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "INSERT INTO {t} "
                    "(fuente, endpoint, ventana, observado_en, "
                    "total_elements, error, error_accion, accion) "
                    "VALUES (%s, %s, %s, COALESCE(%s, now()), %s, %s, %s, %s)"
                ).format(t=sql.Identifier(TABLA)),
                (
                    fuente,
                    endpoint,
                    ventana,
                    observado_en,
                    total_elements,
                    error,
                    error_accion,
                    accion,
                ),
            )
    except psycopg.errors.CheckViolation as exc:
        # Sólo las anomalías de la fuente entran en la jerarquía de errores
        # esperados. Un CHECK sin clasificar sube crudo: ante la duda, que
        # se vea.
        if exc.diag.constraint_name not in _CHECKS_DE_LA_FUENTE:
            raise
        raise ObservacionIncoherente(
            f"la observación de {ventana!r} ({fuente}/{endpoint}) declara "
            f"total_elements={total_elements!r}, que no es un conteo "
            f"positivo: {exc.diag.constraint_name}"
        ) from exc


def ultima_observacion(
    conn: psycopg.Connection,
    *,
    ventana: str,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> dict | None:
    """La observación más reciente de `ventana`, o `None` si nunca se ha
    sondeado. Las ocho columnas de la fila, como diccionario.

    Transacción: del llamante. No sale a la red.

    Por qué: deliberadamente **no** es la línea base de "¿cambió este día?"
    --ésa es `paginas_redactadas.cobertura()`, siempre--, sino si un día se ha
    comprobado alguna vez y qué se decidió. Sin desempate por `id` porque
    dentro de `(fuente, endpoint, ventana)` el grano hace de `observado_en`
    una clave única."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT fuente, endpoint, ventana, observado_en, "
                "total_elements, error, error_accion, accion FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND ventana = %s "
                "ORDER BY observado_en DESC LIMIT 1"
            ).format(t=sql.Identifier(TABLA)),
            (fuente, endpoint, ventana),
        )
        fila = cur.fetchone()
    if fila is None:
        return None
    claves = (
        "fuente",
        "endpoint",
        "ventana",
        "observado_en",
        "total_elements",
        "error",
        "error_accion",
        "accion",
    )
    return dict(zip(claves, fila, strict=True))


class TotalObservado(NamedTuple):
    """Una fila del libro tal cual la lee `totales_desde`: cuándo se sondó el
    día, qué total declaró (`None` si la sonda falló) y qué hizo el barrido con
    él (`accion`)."""

    observado_en: datetime
    total_elements: int | None
    accion: str


def totales_desde(
    conn: psycopg.Connection,
    *,
    ventana: str,
    desde: datetime,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> list[TotalObservado]:
    """Las sondas de `ventana` observadas **después** de `desde`, la más vieja
    primero, cada una con su total y su `accion`. El total es `None` en una
    fila que no lo trae (una sonda que falló). Una fila exactamente en `desde`
    no entra.

    Transacción: del llamante. No sale a la red.

    Por qué las devuelve todas, también las que no traen total o acabaron en
    `fallo`: este módulo no compara nada, y qué filas cuentan como una segunda
    observación completa lo decide el conductor de la proyección
    (`proyeccion.merma_confirmada`, diseño B6 §2.2, DB6-13). Y por qué `>` y no
    `>=`: la observación de `desde` es la primera, la del propio recorrido, y no
    puede confirmarse a sí misma."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT observado_en, total_elements, accion FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND ventana = %s "
                "AND observado_en > %s ORDER BY observado_en"
            ).format(t=sql.Identifier(TABLA)),
            (fuente, endpoint, ventana, desde),
        )
        return [TotalObservado(*fila) for fila in cur.fetchall()]


def ventanas_no_verificadas_desde(
    conn: psycopg.Connection,
    *,
    antes_de: datetime,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> list[str]:
    """Las ventanas cuya última VERIFICACIÓN es anterior a `antes_de`, o que
    nunca se han verificado con éxito, ordenadas por ventana.

    Una ventana que nunca aparece en el libro no sale aquí: "nunca vista" lo
    detecta `barrido.completitud_del_rango` cruzando su calendario contra
    `paginas_redactadas.cobertura`, no este libro.

    `ACCION_FALLO` **no** cuenta como verificación; las otras cuatro sí,
    `ACCION_VACIA` incluida. Una ventana cuya única observación histórica es un
    fallo tiene que aparecer sea cual sea `antes_de`: de ahí el
    `OR count(...) = 0`, porque `max(...) FILTER (...)` sobre un grupo sin
    ninguna fila que verifique da `NULL` y `NULL < antes_de` es `NULL`.

    Transacción: del llamante. No sale a la red.

    Por qué: una fila de fallo es constancia de que la sonda falló, no de que
    el día quedó comprobado; contarla dejaría de mirar justo el día que más
    necesita que lo vuelvan a mirar. Medido: 43-48 ms sobre 626.340 filas, así
    que el `Seq Scan` del `GROUP BY` no justifica un índice nuevo."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT ventana FROM {t} "
                "WHERE fuente = %s AND endpoint = %s "
                "GROUP BY ventana "
                "HAVING max(observado_en) FILTER (WHERE accion = ANY(%s)) < %s "
                "OR count(*) FILTER (WHERE accion = ANY(%s)) = 0 "
                "ORDER BY ventana"
            ).format(t=sql.Identifier(TABLA)),
            (
                fuente,
                endpoint,
                list(_ACCIONES_QUE_VERIFICAN),
                antes_de,
                list(_ACCIONES_QUE_VERIFICAN),
            ),
        )
        return [fila[0] for fila in cur.fetchall()]


def reparto_del_rango(
    conn: psycopg.Connection,
    *,
    ventanas: Sequence[str],
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> dict[str, str | None]:
    """La última `accion` del libro para cada una de `ventanas`, y `None`
    para las que no tienen ninguna fila.

    El calendario llega entero en `ventanas` y esta función no fabrica ninguno,
    sólo contesta *sobre* uno recibido. El orden de las claves es el de
    `ventanas`, así que un calendario ordenado da un reparto ordenado.

    `ValueError` si `ventanas` viene vacío: un reparto de cero días no tiene
    nada que decir y lo diría en verde.

    Transacción: del llamante. No sale a la red.

    Por qué el `LEFT JOIN` contra `unnest(ventanas)` con el calendario a la
    izquierda: manda el calendario, no las filas, así que un día sin ninguna
    fila sale igual con `None`. Un `WHERE ventana = ANY(...) GROUP BY ventana`
    devolvería cero filas sobre un libro vacío, y eso se lee como limpio."""
    if not ventanas:
        raise ValueError(
            "reparto_del_rango necesita al menos una ventana: un reparto "
            "de cero días diría que no falta nada sin haber mirado nada"
        )

    lista = list(ventanas)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT c.ventana, u.accion "
                "FROM unnest(%s::text[]) AS c(ventana) "
                "LEFT JOIN LATERAL ("
                "  SELECT accion FROM {t} AS o "
                "  WHERE o.fuente = %s AND o.endpoint = %s "
                "    AND o.ventana = c.ventana "
                "  ORDER BY o.observado_en DESC LIMIT 1"
                ") AS u ON true"
            ).format(t=sql.Identifier(TABLA)),
            (lista, fuente, endpoint),
        )
        encontrado: dict[str, str | None] = dict(cur.fetchall())

    # Reconstruido desde el calendario, no desde lo que devolvió la consulta:
    # si el `LEFT JOIN` dejara de ser exterior, el día perdido tiene que
    # aparecer como `None` -- nunca desaparecer.
    reparto: dict[str, str | None] = {v: encontrado.get(v) for v in lista}
    if len(reparto) != len(set(lista)):  # pragma: no cover - defensivo
        raise ValueError(
            f"el reparto tiene {len(reparto)} días para un calendario de "
            f"{len(set(lista))}: la consulta no cubrió el calendario"
        )
    return reparto
