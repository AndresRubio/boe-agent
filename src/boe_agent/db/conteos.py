"""El libro de conteos: una observación por cada vez que el barrido (unidad
3) pregunta a la fuente cuántos registros declara un día.

**Este módulo no compara nada.** Decidir si un día cambió, si hay que
volver a paginarlo o si la sonda falló es trabajo del barrido
(`boe_agent.comandos.barrido`, tarea 2). Lo que hay aquí es la tabla que deja
constancia de lo que pasó: `registrar_observacion` escribe una fila,
`ultima_observacion` lee la más reciente de una ventana,
`ventanas_no_verificadas_desde` dice qué ventanas llevan sin comprobarse
desde un instante dado -- lo que necesita el re-barrido periódico -- y
`reparto_del_rango` dice, para un calendario que le pasan entero, cuál
fue la última acción de cada día **y qué días no tienen ninguna fila**,
que es lo que el backfill de un año necesita y ninguna de las otras dos
contesta.

La decisión que sostiene todo esto -- el libro es un registro de observaciones,
no una caché de la verdad, y la línea base de "¿cambió este día?" es siempre
`paginas_redactadas.cobertura()`, nunca un conteo copiado aquí y comparado
después -- está tomada en `.superpowers/sdd/unidad-3-conteos/PLAN.md` y no se
rediscute en este módulo; se limita a proveer el registro que esa decisión
necesita.
"""

from collections.abc import Sequence
from datetime import datetime

import psycopg
from psycopg import sql

from boe_agent.db.paginas_redactadas import FUENTE_BDNS
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.fuentes import bdns

#: Se compone con `sql.Identifier`, igual que en `paginas_redactadas.py` y
#: `taxonomias.py`, por consistencia de estilo: es una constante y ningún test
#: la sustituye.
#:
#: **Pública**, y no por estilo: el modo de sólo lectura de `barrido` tiene que
#: poder comprobar que esta tabla existe **sin crearla**, y para eso hay que
#: nombrarla desde fuera. Escribir el nombre a mano allí sería una segunda
#: copia con la divergencia de siempre esperando.
TABLA = "conteos_dia"

#: El conjunto cerrado de `accion`, igual que lo exige el CHECK
#: `conteos_dia_accion_valida` de `0006_conteos_dia.sql`. Se expone aquí
#: para que el barrido (tarea 2) no tenga que repetir las cinco cadenas a
#: mano ni pueda divergir de lo que la base de datos acepta --
#: `test_accion_valida_acepta_exactamente_ACCIONES` compara este conjunto
#: contra `pg_get_constraintdef`, así que la promesa está pinchada, no solo
#: escrita.
ACCION_INGERIDA = "ingerida"
ACCION_REPAGINADA = "repaginada"
ACCION_SIN_CAMBIOS = "sin_cambios"
ACCION_VACIA = "vacia"
ACCION_FALLO = "fallo"

ACCIONES = frozenset(
    {ACCION_INGERIDA, ACCION_REPAGINADA, ACCION_SIN_CAMBIOS, ACCION_VACIA, ACCION_FALLO}
)

#: Las acciones que cuentan como una VERIFICACIÓN para
#: `ventanas_no_verificadas_desde`: todo salvo `ACCION_FALLO`. `ACCION_VACIA`
#: cuenta -- un día confirmado vacío es un hecho comprobado, no una
#: comprobación pendiente --, y es la única razón por la que esta constante
#: no es simplemente "todas menos fallo" escrito en la propia consulta.
_ACCIONES_QUE_VERIFICAN = ACCIONES - {ACCION_FALLO}

#: Las CHECK de `conteos_dia` que describen una **anomalía de la fuente**.
#: `total_elements` llega tal cual lo devolvió `bdns.contar_concesiones`: esta
#: función no le da sentido, igual que `paginas_redactadas.guardar_pagina`
#: tampoco se lo da al de una página. Un valor no positivo es algo que dijo la
#: fuente, no un bug.
_CHECKS_DE_LA_FUENTE = frozenset(
    {
        "conteos_dia_total_elements_positivo",
    }
)

#: Las que sólo pueden saltar por un **fallo de quien llama**: qué columnas
#: rellenar y qué `accion` usar lo decide siempre nuestro código, nunca la
#: fuente. Suben crudas, fuera de `ErrorIngesta`, por el mismo motivo que en
#: `paginas_redactadas.py`: no son algo de lo que informar, sino algo que
#: arreglar.
#:
#: - `conteos_dia_conteo_xor_error`: pasar `total_elements` y `error` a la
#:   vez (o ninguno de los dos) para la SONDA.
#: - `conteos_dia_accion_valida`: una `accion` fuera del conjunto cerrado.
#: - `conteos_dia_accion_coherente`: una `accion` que no cuadra con el par
#:   `error`/`error_accion` -- p. ej. `accion='sin_cambios'` con `error`
#:   relleno, o `accion='fallo'` sin ningún diagnóstico.
#: - `conteos_dia_ventana_es_iso`: una `ventana` que no es 'AAAA-MM-DD'.
#:   El barrido es el primer módulo que fabrica fechas por aritmética; un
#:   `dd/mm/aaaa` colado aquí es un bug de esa aritmética, no algo que
#:   haya dicho la fuente.
#: - `conteos_dia_error_no_vacio` / `conteos_dia_error_accion_no_vacio`:
#:   una cadena de error vacía -- estas dos columnas las escribe siempre
#:   nuestro propio código.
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
    a cero o negativo. Es la versión estructural del criterio "un 0 nunca se
    guarda como conteo" --un día genuinamente vacío es `ACCION_VACIA`--, y por
    eso lo impide la base y no un `if` que alguien podría olvidar;
    `test_la_bd_rechaza_un_cero_sin_pasar_por_el_modulo` existe para que ese
    refactor no pase inadvertido.

    **No se traduce toda violación de CHECK, sólo ésta.** El resto describe una
    llamada mal construida y sube cruda: ver `_CHECKS_DE_LA_FUENTE` /
    `_CHECKS_DE_ESTE_CODIGO` y el test que compara las dos listas contra
    `pg_constraint`."""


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
    """Anota en el libro que se sondeó `ventana` y qué se decidió hacer.

    `total_elements` / `error` describen la SONDA (`pageSize=1`) y son
    mutuamente excluyentes: dio un número, o dio un fallo, nunca las dos ni
    ninguna. `error_accion` es distinto -- describe por qué falló lo que se
    hizo DESPUÉS de la sonda (el re-paginado, la comprobación de
    `paginas_redactadas.cobertura`) -- y por eso convive con un
    `total_elements` no nulo: el día cuya sonda funcionó pero cuyo re-paginado
    se cayó conserva su conteo y su diagnóstico, que es justo el día que la
    historia de conteos no puede permitirse perder. `accion` tiene que estar en
    `ACCIONES` y ser coherente con ese par. Las tres reglas las impone la base
    (`conteos_dia_conteo_xor_error`, `_accion_valida`, `_accion_coherente`) y
    no se repiten aquí en Python, para que no haya dos sitios que diverjan.

    `observado_en` es para pruebas y para un re-barrido que quiera un instante
    común a toda la pasada; si no se pasa, el `COALESCE` lo resuelve con
    `now()`. **`now()` en Postgres es `transaction_timestamp()`**, el instante
    en que arrancó la transacción y no el del INSERT: en el camino
    `sin_cambios` la transacción empieza en la consulta de
    `paginas_redactadas.cobertura`, así que la fila queda marcada con el
    instante de esa consulta. Inofensivo para lo que el libro contesta (el
    orden entre pasadas se conserva), pero quien mida latencias con esta
    columna estaría midiendo otra cosa.

    **La transacción es del llamante**, también cuando esto lanza --
    `conn.autocommit` debe ser False. A diferencia de
    `paginas_redactadas.guardar_pagina` (que sí hace `rollback` en su manejador
    porque es dueña de su transacción, "una página, un commit"), aquí tras una
    `ObservacionIncoherente` la conexión queda en `InFailedSqlTransaction`
    hasta que **el llamante** haga `conn.rollback()`. No es un detalle interno:
    registrar la fila de `ACCION_FALLO` que describe el rechazo en esa misma
    transacción, sin rollback de por medio, no escribe nada -- y el día con la
    anomalía se quedaría sin constancia ninguna, ni el conteo (rechazado) ni el
    fallo (imposible de escribir), que es el criterio 5 invertido. Conviene que
    esta observación no comparta transacción con trabajo que un rollback se
    llevaría por delante.

    Lanza `ObservacionIncoherente` si `total_elements` no es positivo. Cualquier
    otra violación (CHECK sin clasificar, el grano UNIQUE, un NOT NULL) sube
    cruda: son fallos de quien llama, no anomalías que informar."""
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
        # Solo las anomalías de la fuente entran en la jerarquía de
        # errores esperados. Lo demás -- incluido un CHECK sin clasificar
        # todavía -- sube crudo: ante la duda, que se vea.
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
    sondeado.

    Deliberadamente **no** es la línea base de "¿cambió este día?" -- ésa es
    `paginas_redactadas.cobertura()`, siempre. Ésta contesta lo que el libro sí
    existe para contestar: si un día se ha comprobado alguna vez y qué se
    decidió.

    Sin desempate por `id`: dentro de `(fuente, endpoint, ventana)`, que es lo
    que filtra el `WHERE`, `conteos_dia_grano` hace de `observado_en` una clave
    única. La transacción es del llamante."""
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


def ventanas_no_verificadas_desde(
    conn: psycopg.Connection,
    *,
    antes_de: datetime,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> list[str]:
    """Las ventanas cuya última VERIFICACIÓN es anterior a `antes_de`, o que
    nunca se han verificado con éxito.

    Es lo que necesita el re-barrido periódico: no "qué ventanas hay en el
    rango" --eso lo decide quien recorre el rango explícito; esta función no
    conoce ningún calendario-- sino "de las que ya se han mirado alguna vez,
    cuáles hay que volver a mirar". Una ventana que nunca aparece en el libro
    no sale aquí: "nunca vista" lo detecta `barrido.completitud_del_rango`
    cruzando su calendario contra `paginas_redactadas.cobertura`, no este libro.

    **`ACCION_FALLO` NO cuenta como verificación**: una fila de fallo es la
    constancia de que la sonda o el re-paginado fallaron, no de que el día
    quedó comprobado, y tratarla como verificación es el defecto que esta
    unidad existe para prevenir -- el día que más necesita que lo vuelvan a
    mirar sería justo el que el re-barrido deja de mirar, y *porque* falló. Las
    otras cuatro sí cuentan, `ACCION_VACIA` incluida: un día que la fuente
    declara vacío es un hecho comprobado, y tratarlo como "sin verificar" lo
    devolvería al re-barrido para siempre sin que nada fuera a cambiar en él.

    Una ventana cuya ÚNICA observación histórica es un fallo tiene que
    aparecer sea cual sea `antes_de`: de ahí el `OR count(...) = 0`. El
    `max(...) FILTER (...)` sobre un grupo sin ninguna fila que verifique da
    `NULL`, y `NULL < antes_de` es `NULL`, así que sin esa segunda rama la fila
    se descartaría -- el mismo bug con otra cara.

    `GROUP BY` en vez de subconsulta correlacionada: la misma
    última-observación-por-grupo que `paginas_redactadas.cobertura` hace con
    `DISTINCT ON`, aquí sin las demás columnas. Medido sobre 626.340 filas (142
    MB): 43-48 ms, `Seq Scan` + `HashAggregate` paralelo, que el planificador
    prefiere al índice del grano porque `fuente` y `endpoint` no discriminan
    nada. Frente a un barrido de menos de tres minutos para la historia
    completa no justifica un índice nuevo; si algún día importa, la vía es
    pasarle el rango explícito que el barrido ya tiene.

    La transacción es del llamante, igual que el resto del módulo."""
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

    Es la mitad de libro de la pregunta que el backfill de un año no podía
    hacer: *"¿qué días de este calendario no se han intentado nunca?"*. La otra
    mitad --cruzar lo que el libro AFIRMA contra lo que L0 sostiene-- es
    `barrido.completitud_del_rango`, porque este módulo no compara nada.

    **El calendario llega entero en `ventanas`**, fabricado por
    `barrido.dias_del_rango`: esta función tampoco conoce ninguno, sólo sabe
    contestar *sobre* uno recibido. `ultima_observacion` contesta de un día, y
    repetirla 365 veces son 365 viajes de ida y vuelta para una sola consulta.

    **El calendario manda, no las filas.** `LEFT JOIN` contra
    `unnest(ventanas)` con el calendario a la izquierda: un día sin ninguna
    fila sale igual, con `None`. No es estilo, es la única forma que no se
    satisface a sí misma -- un `WHERE ventana = ANY(...) GROUP BY ventana`
    devolvería cero filas sobre un libro vacío, y cero filas leídas como "nada
    que informar" es el barrido roto que devuelve cero y se lee como limpio.
    Aquí un calendario de 365 días devuelve 365 `None`.

    `ventanas` vacío se rechaza en vez de devolver `{}`: un reparto de cero
    días no tiene nada que decir y lo diría en verde -- el mismo motivo por el
    que `dias_del_rango` rechaza un rango invertido.

    El orden de las claves es el de `ventanas`, así que un calendario ordenado
    da un reparto ordenado. La transacción es del llamante."""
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
        encontrado = dict(cur.fetchall())

    # Reconstruido desde el calendario, no desde lo que devolvió la
    # consulta: si algún día el `LEFT JOIN` dejara de ser exterior, el día
    # perdido tendría que aparecer como `None` -- nunca desaparecer.
    reparto: dict[str, str | None] = {v: encontrado.get(v) for v in lista}
    if len(reparto) != len(set(lista)):  # pragma: no cover - defensivo
        raise ValueError(
            f"el reparto tiene {len(reparto)} días para un calendario de "
            f"{len(set(lista))}: la consulta no cubrió el calendario"
        )
    return reparto
