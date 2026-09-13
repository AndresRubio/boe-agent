"""El libro de conteos: una observación por cada vez que el barrido (unidad
3) pregunta a la fuente cuántos registros declara un día.

**Este módulo no compara nada.** Decidir si un día cambió, si hay que
volver a paginarlo o si la sonda falló es trabajo del barrido
(`boe_agent.barrido`, tarea 2). Lo que hay aquí es la tabla que deja
constancia de lo que pasó: `registrar_observacion` escribe una fila,
`ultima_observacion` lee la más reciente de una ventana,
`ventanas_no_verificadas_desde` dice qué ventanas llevan sin comprobarse
desde un instante dado -- lo que necesita el re-barrido periódico -- y
`reparto_del_rango` dice, para un calendario que le pasan entero, cuál
fue la última acción de cada día **y qué días no tienen ninguna fila**,
que es lo que el backfill de un año necesita y ninguna de las otras dos
contesta.

La decisión que sostiene todo esto -- el libro es un registro de
observaciones, no una caché de la verdad, y la línea base de "¿cambió este
día?" es siempre `l0.cobertura()`, nunca un conteo copiado aquí y
comparado después -- está tomada en
`.superpowers/sdd/unidad-3-conteos/PLAN.md` y no se rediscute en este
módulo; se limita a proveer el registro que esa decisión necesita.
"""

from collections.abc import Sequence
from datetime import datetime

import psycopg
from psycopg import sql

from boe_agent.db.l0 import FUENTE_BDNS
from boe_agent.errores import ErrorIngesta
from boe_agent.fuentes import bdns

#: La tabla se compone con `sql.Identifier`, igual que en `l0.py` y
#: `taxonomias.py`, por consistencia de estilo: es una constante y ningún
#: test de este fichero la sustituye hoy (a diferencia de
#: `test_l0.py::test_una_columna_jsonb_se_detecta...`, que sí monkeypatchea
#: `l0.TABLA` para reproducir un fallo de esquema sin tocar la tabla real
#: -- aquí no hay un escenario equivalente que lo motive). Revisión,
#: hallazgo m5: la versión anterior de este comentario afirmaba que sí se
#: sustituía, y no era cierto.
#:
#: **Pública desde la unidad 6, tarea 4**, y no por estilo: el modo de
#: sólo lectura de `barrido` tiene que poder comprobar que esta tabla
#: existe **sin crearla**, y para eso hay que nombrarla desde fuera.
#: Escribir el nombre a mano allí sería una segunda copia, con la
#: divergencia de siempre esperando; leer una constante privada desde
#: otro módulo sería lo mismo peor contado.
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

#: Las restricciones CHECK de `conteos_dia` que describen una **anomalía de
#: la fuente**. `total_elements` llega a `registrar_observacion` tal cual
#: lo devolvió `bdns.contar_concesiones` (o la sonda equivalente): esta
#: función no le da sentido, igual que `l0.guardar_pagina` tampoco se lo
#: da al `total_elements` de una página antes de escribirla. Un valor no
#: positivo describe algo que dijo la fuente, no un bug de este código.
_CHECKS_DE_LA_FUENTE = frozenset(
    {
        "conteos_dia_total_elements_positivo",
    }
)

#: Las que solo pueden saltar por un **fallo de quien llama** a este
#: módulo: qué columnas rellenar y qué `accion` usar lo decide siempre
#: nuestro propio código (el barrido, o un test), nunca la fuente. Suben
#: crudas, fuera de `ErrorIngesta`, por el mismo motivo que en `l0.py`: no
#: son algo de lo que informar, sino algo que arreglar.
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

    Hoy solo cubre `conteos_dia_total_elements_positivo`: un
    `total_elements` que llega a cero o en negativo. Es la versión
    estructural del criterio "un 0 nunca se guarda como conteo" -- un día
    genuinamente vacío es `ACCION_VACIA`, no un cero en esta columna --, y
    por eso es la base de datos quien lo impide, no un `if` en
    `registrar_observacion` que alguien podría olvidar añadir la próxima
    vez que este módulo cambie (o, peor, que moviera la guarda actual de la
    base de datos a Python: `test_la_bd_rechaza_un_cero_sin_pasar_por_el_modulo`
    existe precisamente para que ese refactor no pase inadvertido).

    **No se traduce toda violación de CHECK, solo esta.** El resto --
    `conteo_xor_error`, `accion_valida`, `accion_coherente`,
    `ventana_es_iso`, las dos de cadena no vacía -- describen una llamada
    mal construida, no una anomalía de la fuente, y suben crudas: ver
    `_CHECKS_DE_LA_FUENTE` / `_CHECKS_DE_ESTE_CODIGO` y el test que compara
    las dos listas contra `pg_constraint`."""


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
    mutuamente excluyentes: dio un número, o dio un fallo, nunca las dos
    cosas ni ninguna. `error_accion` es distinto y describe por qué falló
    lo QUE HICIMOS DESPUÉS de la sonda -- el re-paginado, o la comprobación
    de `l0.cobertura` --, y por eso puede convivir con un `total_elements`
    no nulo: el día cuya sonda funcionó pero cuyo re-paginado se cayó
    conserva su conteo de sonda en `total_elements` y su diagnóstico en
    `error_accion`, que es justamente el día que la historia de conteos
    (PLAN.md, "The history of how counts move") no puede permitirse perder.
    `accion` tiene que ser una de `ACCIONES` y coherente con el par de
    columnas de más arriba. Las tres reglas las hace cumplir la base de
    datos (`conteos_dia_conteo_xor_error`, `conteos_dia_accion_valida`,
    `conteos_dia_accion_coherente`); esta función no las repite en Python
    para que no haya dos sitios donde pudieran divergir -- ver el test de
    completitud sobre `pg_constraint` y
    `test_la_bd_rechaza_un_cero_sin_pasar_por_el_modulo`, que existe
    precisamente para que nadie mueva esa guarda a un `if`.

    `observado_en` es para pruebas y para un re-barrido que quiera que
    todas las observaciones de una misma pasada compartan instante; si no
    se pasa, el `COALESCE` de más abajo lo resuelve contra `now()` (no
    contra el `DEFAULT` de la columna, que con esta ruta nunca se alcanza:
    el INSERT siempre nombra `observado_en`).

    Y `now()` en Postgres es `transaction_timestamp()`, **el instante en
    que arrancó la transacción, no el del INSERT** -- la versión anterior
    de este párrafo decía lo contrario (revisión de rama, hallazgo m5).
    La diferencia se ve en el camino `sin_cambios` del barrido, donde la
    transacción empieza en la consulta de `l0.cobertura` y el INSERT llega
    después: la fila queda marcada con el instante de la consulta. Es
    inofensivo para lo que el libro contesta (el orden entre pasadas se
    conserva), pero quien mida latencias con esta columna estaría midiendo
    otra cosa.

    **La transacción es del llamante.** Como `l0.cobertura`, esta función
    no hace `commit` ni `rollback`: quien abra la conexión decide cuándo
    termina la transacción, también cuando esto lanza.

    **Si esto lanza, la transacción queda abortada.** A diferencia de
    `l0.guardar_pagina` (que sí hace `conn.rollback()` en su manejador de
    `CheckViolation` porque es dueña de su propia transacción, "una
    página, un commit"), esta función no es dueña de nada y no puede
    decidir por el llamante cuándo cerrar su transacción -- pero eso
    significa que, tras una `ObservacionIncoherente`, la conexión queda en
    `InFailedSqlTransaction` hasta que **el llamante** haga `conn.rollback()`.
    Es responsabilidad de quien llama, no un detalle interno: intentar
    registrar la fila de `accion=ACCION_FALLO` que describe el rechazo, en
    la misma transacción y sin ese `rollback()` de por medio, no escribe
    nada -- el día con la anomalía se quedaría sin ninguna constancia, ni
    el conteo (rechazado) ni el fallo (imposible de escribir), que es el
    criterio 5 invertido. Por eso conviene que esta observación no
    comparta transacción con trabajo que un `rollback()` posterior se
    llevaría por delante.

    Precondición: `conn.autocommit` debe ser False, por el mismo motivo
    que en `l0.guardar_pagina` y `migraciones.aplicar`: sin eso no hay
    transacción que el llamante controle.

    Lanza `ObservacionIncoherente` si `total_elements` no es positivo.
    Cualquier otra violación de CHECK, o de las restricciones sin CHECK (el
    grano UNIQUE, un NOT NULL), sube cruda: son fallos de quien llama, no
    anomalías de la fuente que informar."""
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

    Deliberadamente **no** es la línea base de "¿cambió este día?" -- esa
    es `l0.cobertura()`, siempre, ver el módulo `PLAN.md` referenciado
    arriba. Esta función es para lo que el libro sí existe para contestar:
    si un día se ha comprobado alguna vez y qué se decidió la última vez
    que se hizo (útil para el criterio "un día verificado deja constancia
    de que se comprobó").

    Sin desempate por `id`: dentro de `(fuente, endpoint, ventana)` -- que
    es exactamente lo que filtra el `WHERE` -- `conteos_dia_grano` hace de
    `observado_en` una clave única, así que dos filas de este resultado no
    pueden compartir `observado_en` y no hay empate que deshacer. La
    transacción es del llamante: esta función solo lee y no cierra nada."""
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

    Es lo que necesita el re-barrido periódico completo: no "qué ventanas
    hay en el rango" -- eso lo decide quien recorre el rango explícito,
    nunca esta función, que no conoce ningún calendario --, sino "de las
    que ya se han mirado alguna vez, cuáles necesitan que se las vuelva a
    mirar". Una ventana que no aparece nunca en el libro no sale en esta
    lista: "nunca vista" y "vista hace tiempo, o solo vista sin éxito" son
    cosas distintas, y la primera la detecta el barrido comparando su
    rango explícito contra `l0.cobertura()`, no este libro.

    Esa frase describía hasta la unidad 6 algo que **no existía en ningún
    sitio del repositorio**: el barrido no tenía cómo preguntar por un
    rango. Ya lo tiene, y sigue siendo el barrido quien lo hace --
    `barrido.completitud_del_rango`, que fabrica el calendario con
    `dias_del_rango` y cruza contra `l0.cobertura` --, apoyándose en
    `reparto_del_rango` de este mismo módulo para la mitad de libro.
    `reparto_del_rango` tampoco conoce ningún calendario: se lo pasan.

    **Qué cuenta como "verificación" y qué no, y por qué.** `ACCION_FALLO`
    NO cuenta: una fila con `accion='fallo'` es la constancia de que la
    sonda o el re-paginado fallaron, no de que el día quedó comprobado, y
    tratarla como una verificación es precisamente el defecto que esta
    unidad existe para prevenir -- el día que más necesita que lo vuelvan a
    mirar (aquel cuyo re-paginado se cayó) sería justo el que el re-barrido
    periódico deja de mirar, y lo dejaría de mirar *porque* falló. Las
    otras cuatro acciones SÍ cuentan, `ACCION_VACIA` incluida: un día que
    la fuente declara vacío es un hecho comprobado y registrado -- no una
    comprobación pendiente ni un fallo -- y tratarlo como "sin verificar"
    lo devolvería al re-barrido para siempre sin que nada fuera a cambiar
    nunca en él.

    Una ventana cuya ÚNICA observación de toda su historia es un fallo
    (nunca se ha verificado con éxito ni una sola vez) tiene que aparecer
    aquí sea cual sea `antes_de`: de ahí el `OR count(...) = 0` --
    `max(observado_en) FILTER (WHERE accion IN verifican)` sobre un grupo
    sin ninguna fila que verifique da SQL `NULL`, y `NULL < antes_de` es
    `NULL` (ni verdadero ni falso), así que sin esta segunda rama la fila
    se descartaría en vez de aparecer: el mismo bug de "un fallo cuenta
    como verificación", con otra cara.

    `GROUP BY` en vez de una subconsulta correlacionada por ventana: es la
    misma última-observación-por-grupo que `l0.cobertura` calcula con
    `DISTINCT ON`, aquí sin necesitar las demás columnas. Medido sobre
    626.340 filas (un año de barrido diario completo sobre 1.716 días de
    historia, 142 MB): 43-48 ms, un `Seq Scan` + `HashAggregate` paralelo
    que el planificador prefiere al índice del grano porque `fuente` y
    `endpoint` no discriminan nada aquí -- frente a un barrido medido en
    menos de tres minutos para la historia completa (PLAN.md, addendum),
    es una fracción despreciable del trabajo y no justifica un índice
    nuevo; si algún día importa, la vía es pasarle el rango explícito que
    el barrido ya tiene, no indexar una consulta sin selectividad.

    La transacción es del llamante, igual que el resto de este módulo."""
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
    hacer: *"¿qué días de este calendario no se han intentado nunca?"*. La
    otra mitad -- cruzar lo que el libro AFIRMA contra lo que L0 sostiene
    -- es `barrido.completitud_del_rango`, porque este módulo no compara
    nada (ver la cabecera).

    **Por qué esto no contradice a `ventanas_no_verificadas_desde`.** Esa
    función dice de sí misma que "no conoce ningún calendario" y que quien
    recorre el rango explícito es el barrido. Sigue siendo verdad, y esta
    función tampoco lo conoce: **el calendario llega entero en `ventanas`**,
    fabricado por `barrido.dias_del_rango`, que es la única aritmética de
    fechas del proyecto y la única que sabe que después del 28 de febrero
    de 2026 viene el 1 de marzo. Lo que esta función añade no es un
    calendario propio sino la capacidad de contestar *sobre* uno recibido,
    que es justo lo que aquel docstring remitía al barrido y el barrido no
    tenía cómo preguntar: `ultima_observacion` contesta de un día, y
    repetirla 365 veces son 365 viajes de ida y vuelta para una pregunta
    que es una sola consulta.

    **El calendario manda, no las filas.** La consulta es un `LEFT JOIN`
    contra `unnest(ventanas)`, con el calendario en el lado izquierdo: un
    día sin ninguna fila sale igual, con `None`. Esto no es una
    preferencia de estilo -- es la única forma que no se satisface a sí
    misma. Un `SELECT ... WHERE ventana = ANY(...) GROUP BY ventana`
    devolvería, sobre un libro vacío, cero filas; y cero filas leídas como
    "nada que informar" es exactamente el barrido roto que devuelve cero y
    se lee como limpio. Aquí, sobre un libro vacío, un calendario de 365
    días devuelve 365 `None`.

    `ventanas` vacío se rechaza en vez de devolver `{}`: un reparto de
    cero días no tiene nada que decir y lo diría en verde, que es el mismo
    motivo por el que `dias_del_rango` rechaza un rango invertido en vez
    de devolver una lista vacía.

    El orden de las claves es el de `ventanas` (los `dict` de Python
    conservan el de inserción), así que quien pase un calendario ordenado
    recibe un reparto ordenado sin tener que volver a ordenarlo.

    La transacción es del llamante, igual que el resto de este módulo:
    esta función lee y no cierra nada."""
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
