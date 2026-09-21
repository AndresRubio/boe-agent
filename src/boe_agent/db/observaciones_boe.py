"""El libro de observaciones del BOE: una fila por cada vez que se intenta
un día y se averigua cómo salió.

**Hermano de `conteos`, no una fuente suya.** Aquel libro anota lo que la
sonda `pageSize=1` de BDNS declaró; éste anota un desenlace, porque el BOE
no tiene sonda: el sumario es a la vez la declaración y el documento. La
razón entera --y por qué `conteos_dia` no se puede reutilizar aunque tenga
columna `fuente`-- está en el encabezado de `0011_observaciones_boe.sql`, y
no se rediscute aquí.

Lo que este módulo existe para contestar es la pregunta que
`documentos_integros` no puede: **qué días de un rango se intentaron alguna
vez**. Un domingo del BOE contesta 404 y `recogida_boe` vuelve antes de
escribir nada, así que en `l0_documentos` `sin_edicion` y `nunca_intentado`
son la misma ausencia -- 4 de los 31 días de enero de 2025 (13%) y 52 de los
365 del año (14,2%).

**Este módulo no decide ningún desenlace.** Mirar si la diferencia de
conjuntos está vacía, si el día era domingo o si el fallo merece parar el
rango es trabajo del conductor (`recogida_boe` y el barrido de la unidad 9).
Aquí sólo está el registro: `registrar_observacion` escribe,
`ultima_observacion` lee un día, `cobertura_del_rango` lee un calendario
entero y `dias_nunca_intentados` responde la pregunta del backfill.

**Tampoco compara la secuencia de ediciones.** `sumario_id` se guarda para
que se pueda -- un hueco en `BOE-S-AAAA-N` es evidencia gratis de un día que
nunca vimos, sin gastar una petición-- pero comprobarla es una decisión de
rango (D9-2), y la regularidad **no es un invariante**: se cumplió en los 27
días de publicación de enero de 2025 y falla fuera del mes (2025-08-15,
desviada en +1).
"""

from collections.abc import Sequence
from datetime import datetime

import psycopg
from psycopg import sql

from boe_agent.dominio.errores import ErrorIngesta

TABLA = "observaciones_boe"

#: El conjunto cerrado de `desenlace`, igual que lo exige el CHECK
#: `observaciones_boe_desenlace_valido` de `0011`. Se expone para que el
#: conductor no repita las cinco cadenas a mano ni pueda divergir de lo que
#: la base acepta.
#:
#: - `completo`: el día tiene sumario y se guardó todo lo declarado.
#: - `incompleto`: el día tiene sumario pero falta algo de lo declarado.
#: - `sin_5a`: el sumario existe pero no trae sección 5A.
#: - `sin_edicion`: el día no tiene sumario (domingo, festivo declarado).
#: - `fallo`: el intento no llegó a un desenlace observable.
#:
#: `sin_5a` y `sin_edicion` son dos hechos distintos y nunca son ciertos a
#: la vez.
DESENLACE_COMPLETO = "completo"
DESENLACE_INCOMPLETO = "incompleto"
DESENLACE_SIN_5A = "sin_5a"
DESENLACE_SIN_EDICION = "sin_edicion"
DESENLACE_FALLO = "fallo"

DESENLACES = frozenset({
    DESENLACE_COMPLETO,
    DESENLACE_INCOMPLETO,
    DESENLACE_SIN_5A,
    DESENLACE_SIN_EDICION,
    DESENLACE_FALLO,
})

#: Lo que constituye la observación, y por tanto lo que se compara para
#: decidir si una re-ejecución tiene algo nuevo que decir. `observado_en`
#: **no está**, a propósito: el instante no es parte de lo observado, y
#: contarlo haría que cada pasada escribiese una fila sobre días que no han
#: cambiado.
_COLUMNAS_OBSERVADAS = ("desenlace", "sumario_id", "declarados", "almacenados", "error")

#: Todo lo que devuelve una lectura, en orden. `observado_en` sí sale: quien
#: lee sí necesita saber cuándo se observó por primera vez este resultado.
_COLUMNAS = ("ventana", "observado_en", *_COLUMNAS_OBSERVADAS)

#: Las CHECK que puede violar **la fuente**: el identificador del sumario lo
#: escribe el BOE, así que una forma rara o un año que no cuadra con la
#: ventana describen algo que dijo la fuente, no un bug. Misma clasificación
#: que `documentos_integros` hace de las dos CHECK análogas de `0009`.
_CHECKS_DE_LA_FUENTE = frozenset({
    "observaciones_boe_sumario_id_bien_formado",
    "observaciones_boe_sumario_anio_concuerda_con_ventana",
})

#: Las que sólo puede violar **este código**. Suben crudas, fuera de
#: `ErrorIngesta`, por la misma razón que en `documentos_integros` y en
#: `paginas_redactadas`: el `except ErrorIngesta` del conductor significa
#: "la fuente devolvió algo raro, anótalo y sigue", y un desenlace mal
#: escrito entrando por esa puerta anotaría un mes entero como días con
#: anomalías mientras el bug sigue ahí.
#:
#: - `..._ventana_es_fecha_iso`: el barrido fabrica fechas por aritmética;
#:   un 'dd/mm/aaaa' colado aquí es un bug de esa aritmética.
#: - `..._desenlace_valido`: un desenlace fuera del conjunto cerrado.
#: - `..._desenlace_coherente`: un desenlace que no cuadra con las cifras --
#:   un 'completo' al que le falta un anuncio, un 'sin_edicion' que declara
#:   cero, un 'fallo' sin diagnóstico.
#: - `..._declarados_no_negativo` / `..._almacenados_no_negativo`: las dos
#:   cifras son tamaños de conjuntos que construimos nosotros, no cifras que
#:   la fuente declare.
#: - `..._error_no_vacio`: la cadena de diagnóstico la escribe este código.
_CHECKS_DE_ESTE_CODIGO = frozenset({
    "observaciones_boe_ventana_es_fecha_iso",
    "observaciones_boe_desenlace_valido",
    "observaciones_boe_desenlace_coherente",
    "observaciones_boe_declarados_no_negativo",
    "observaciones_boe_almacenados_no_negativo",
    "observaciones_boe_error_no_vacio",
})


class ObservacionIncoherente(ErrorIngesta):
    """La observación que se iba a escribir incumple una restricción que la
    fuente puede violar: el identificador del sumario.

    **No se traduce toda violación de CHECK, sólo éstas.** El resto describe
    una llamada mal construida y sube cruda: ver `_CHECKS_DE_LA_FUENTE` /
    `_CHECKS_DE_ESTE_CODIGO` y el test que compara las dos listas contra
    `pg_constraint`, que es lo que impide que una CHECK nueva se quede sin
    clasificar en silencio.
    """


def registrar_observacion(
    conn: psycopg.Connection,
    *,
    ventana: str,
    desenlace: str,
    sumario_id: str | None = None,
    declarados: int | None = None,
    almacenados: int | None = None,
    error: str | None = None,
    observado_en: datetime | None = None,
) -> str:
    """Anota cómo salió `ventana` y confirma. Devuelve el estado:

    - `"nueva"`: no había ninguna observación previa de ese día.
    - `"sin_cambios"`: la última observación dice exactamente lo mismo.
      **No se emite ninguna escritura**, ni siquiera para mover
      `observado_en` -- moverlo diría que se volvió a observar lo que no se
      volvió a mirar, y es la misma regla que `guardar_documento` y
      `guardar_pagina` cumplen.
    - `"cambiada"`: el día dice algo distinto; se añade una observación y la
      anterior se conserva intacta.

    Qué desenlace corresponde a un día lo decide quien llama; aquí no se
    mira ningún calendario ni ninguna diferencia de conjuntos. La coherencia
    entre `desenlace` y las cuatro columnas la impone la base
    (`observaciones_boe_desenlace_coherente`, total sobre los cinco
    desenlaces) y **no se repite aquí en Python**, para que no haya dos
    sitios que puedan diverger.

    Lo que se compara para decidir "sin cambios" son `_COLUMNAS_OBSERVADAS`,
    no sólo el desenlace: un día que pasa de 41-de-42 a 20-de-42 sigue
    siendo `incompleto` y ha cambiado de verdad.

    `observado_en` es para pruebas y para un barrido que quiera un instante
    común a toda la pasada; si no se pasa, lo resuelve el `DEFAULT now()`.
    **No entra en la comparación**: el instante no es parte de lo observado.

    **Esta función confirma su propia transacción**, como
    `guardar_documento` y a diferencia de `conteos.registrar_observacion`.
    Es deliberado: el motivo entero de este libro es que el veredicto de un
    día sobreviva a lo que pase después, y un rollback del día siguiente que
    se llevara por delante la fila de ayer sería el agujero otra vez. Por lo
    mismo el `rollback` tras un rechazo lo hace este módulo: el día
    siguiente tiene que poder escribir su fila sin que el conductor recuerde
    ninguna regla.

    Lanza `ObservacionIncoherente` si el identificador del sumario está mal
    formado o su año no es el de la ventana. Cualquier otra violación sube
    cruda: son fallos de quien llama, no anomalías que informar.
    """
    ultima = ultima_observacion(conn, ventana=ventana)
    if ultima is not None:
        observado = (desenlace, sumario_id, declarados, almacenados, error)
        if tuple(ultima[c] for c in _COLUMNAS_OBSERVADAS) == observado:
            # Cero SQL.
            return "sin_cambios"

    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "INSERT INTO {t} (ventana, observado_en, desenlace,"
                    " sumario_id, declarados, almacenados, error)"
                    " VALUES (%s, COALESCE(%s, now()), %s, %s, %s, %s, %s)"
                ).format(t=sql.Identifier(TABLA)),
                (ventana, observado_en, desenlace, sumario_id,
                 declarados, almacenados, error),
            )
        conn.commit()
    except psycopg.errors.CheckViolation as exc:
        conn.rollback()
        # Sólo las anomalías de la fuente entran en la jerarquía de errores
        # esperados. Lo demás -- incluido un CHECK sin clasificar todavía --
        # sube crudo: ante la duda, que se vea.
        if exc.diag.constraint_name not in _CHECKS_DE_LA_FUENTE:
            raise
        raise ObservacionIncoherente(
            f"la observación de {ventana!r} declara sumario_id={sumario_id!r}: "
            f"{exc.diag.constraint_name}"
        ) from exc

    return "nueva" if ultima is None else "cambiada"


def ultima_observacion(conn: psycopg.Connection, *, ventana: str) -> dict | None:
    """La observación más reciente de `ventana`, o `None` si el día no se ha
    intentado nunca.

    `None` es la respuesta a *«¿se intentó este día alguna vez?»* y es la
    única forma que tiene el sistema de decirlo: en `l0_documentos` un
    domingo sin edición y un día que nadie miró dejan exactamente el mismo
    rastro, que es ninguno.

    Sin desempate por `id`: dentro de una ventana, `observaciones_boe_grano`
    hace de `observado_en` una clave única.
    """
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT {c} FROM {t} WHERE ventana = %s"
                " ORDER BY observado_en DESC LIMIT 1"
            ).format(
                c=sql.SQL(", ").join(sql.Identifier(x) for x in _COLUMNAS),
                t=sql.Identifier(TABLA),
            ),
            (ventana,),
        )
        fila = cur.fetchone()
    if fila is None:
        return None
    return dict(zip(_COLUMNAS, fila, strict=True))


def cobertura_del_rango(
    conn: psycopg.Connection, *, ventanas: Sequence[str]
) -> dict[str, dict | None]:
    """La última observación de cada día de `ventanas`, y `None` para los
    que no tienen ninguna.

    Es la cobertura de nivel 2 --la que habla del calendario-- y lo que
    contesta hay que leerlo con su población entera: *completo **contra el
    sumario que la fuente sirvió***, nunca *completo*. No hay segundo
    testigo del sumario: si el BOE declara de menos, nuestro almacén
    coincide exactamente con la declaración corta y esto informaría del
    100%.

    **El calendario llega entero y manda.** `LEFT JOIN` contra
    `unnest(ventanas)` con el calendario a la izquierda: un día sin ninguna
    fila sale igual, con `None`. No es estilo -- es la única forma que no se
    satisface a sí misma: un `WHERE ventana = ANY(...)` devolvería cero
    filas sobre un libro vacío, y cero filas leídas como "nada que informar"
    es el barrido roto que sale en verde. Aquí un enero entero sobre un
    libro vacío devuelve 31 `None`.

    `ventanas` vacío se rechaza en vez de devolver `{}`: una cobertura de
    cero días no tiene nada que decir y lo diría en verde -- el mismo motivo
    por el que `dias_del_rango` rechaza un rango invertido.

    El orden de las claves es el de `ventanas`. La transacción es de quien
    llama: esto no escribe.
    """
    if not ventanas:
        raise ValueError(
            "cobertura_del_rango necesita al menos una ventana: una "
            "cobertura de cero días diría que no falta nada sin haber "
            "mirado nada"
        )

    lista = list(ventanas)
    columnas_u = sql.SQL(", ").join(
        sql.SQL("u.{}").format(sql.Identifier(x)) for x in _COLUMNAS[1:]
    )
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT c.ventana, {cu}"
                " FROM unnest(%s::text[]) AS c(ventana)"
                " LEFT JOIN LATERAL ("
                "   SELECT {ci} FROM {t} AS o"
                "   WHERE o.ventana = c.ventana"
                "   ORDER BY o.observado_en DESC LIMIT 1"
                " ) AS u ON true"
            ).format(
                cu=columnas_u,
                ci=sql.SQL(", ").join(sql.Identifier(x) for x in _COLUMNAS[1:]),
                t=sql.Identifier(TABLA),
            ),
            (lista,),
        )
        filas = cur.fetchall()

    # `observado_en` a NULL es la marca de que el LATERAL no encontró nada:
    # la columna es NOT NULL en la tabla, así que ninguna fila real puede
    # traerla vacía.
    encontrado = {
        f[0]: dict(zip(_COLUMNAS, f, strict=True)) if f[1] is not None else None
        for f in filas
    }

    # Reconstruido desde el calendario, no desde lo que devolvió la
    # consulta: si algún día el `LEFT JOIN` dejara de ser exterior, el día
    # perdido tendría que aparecer como `None` -- nunca desaparecer.
    #
    # **Medido, y por eso se deja escrito:** quitarle el `LEFT` a la
    # consulta de arriba no pone ni un test en rojo. No es un agujero en la
    # batería -- es que esta línea y aquel `LEFT` sostienen la misma
    # propiedad por dos caminos, y con ella puesta la mutación es
    # equivalente. Quien quite una de las dos "porque la otra ya lo cubre"
    # se queda sin red: la que de verdad la sostiene es ésta.
    cobertura: dict[str, dict | None] = {v: encontrado.get(v) for v in lista}
    if len(cobertura) != len(set(lista)):  # pragma: no cover - defensivo
        raise ValueError(
            f"la cobertura tiene {len(cobertura)} días para un calendario de "
            f"{len(set(lista))}: la consulta no cubrió el calendario"
        )
    return cobertura


def dias_nunca_intentados(
    conn: psycopg.Connection, *, ventanas: Sequence[str]
) -> list[str]:
    """Los días de `ventanas` que no tienen ninguna observación, en el orden
    del calendario.

    **Un día que falló NO sale aquí**: se intentó, y se sabe por qué no
    salió. Quien quiera volver a por él mira su desenlace. Fundirlo con
    "nunca mirado" daría al operador un solo parte para dos situaciones que
    piden cosas distintas -- y es el error simétrico del que esta tabla
    corrige: un domingo sin edición tampoco es un día sin mirar.

    Escrito sobre `cobertura_del_rango` y no con su propia consulta: "nunca
    intentado" es `None` en la cobertura, y dos definiciones de lo mismo
    divergen.
    """
    return [v for v, o in cobertura_del_rango(conn, ventanas=ventanas).items()
            if o is None]
