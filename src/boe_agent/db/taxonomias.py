"""Carga de las 8 dimensiones de taxonomía de BDNS: versionado append-only.

BDNS no expone fecha de modificación y advierte que sus datos son "de
naturaleza dinámica ... sometidos a correcciones". El hash de contenido es
la única manera de detectar que un registro cambió tras publicarse. Ver
docs/superpowers/specs/storage/05-versionado.md y
docs/superpowers/specs/storage/04-taxonomias.md.
"""

from collections.abc import Callable
import hashlib
import json

import psycopg
from psycopg import sql

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.errores import ErrorIngesta
from boe_agent.fuentes import bdns
from boe_agent.http import Cliente

#: Se guarda junto a cada fila cargada para poder saber, en retrospectiva,
#: qué versión de esta lógica produjo esa fila.
PARSER_VERSION = "taxonomias/1"

#: Columnas extra que puede llevar un registro, además de id/descripcion.
#: Solo `regiones` las trae hoy; una tabla sin estas claves en sus
#: registros simplemente no las inserta.
_COLUMNAS_EXTRA = ("id_padre", "nivel")

#: Se rechaza un lote que conserve menos filas vigentes que esta
#: proporción de las que hay actualmente vigentes. Una proporción y no un
#: suelo declarado por tabla: un suelo fijo es una segunda copia de la
#: verdad que se queda desfasada según BDNS crece, mientras que una
#: proporción de lo que ya hay almacenado no necesita revisarse nunca. Con
#: la tabla vacía el umbral vale cero, así que la primera carga no
#: necesita tratarse como caso especial.
#:
#: Lo que se mide es la *supervivencia* -- cuántos de los ids vigentes
#: siguen en el lote --, no el tamaño del lote. Contar lo que llega no
#: dice nada sobre lo que se conserva: 21 registros con ids 101..121
#: frente a 21 vigentes con ids 1..21 cumple `21 >= 0.8 * 21` y tumba las
#: 21 filas vigentes, que es exactamente el vaciado silencioso que esta
#: guarda existe para impedir.
#:
#: La comparación es en coma flotante y 0.8 no es exactamente 4/5 en
#: binario (0.8*6 da 4.800000000000001). Importaría si `0.8*n` cayera
#: justo por encima de un entero: un lote exactamente en el 80% se
#: rechazaría, y el 80% exacto no es "por debajo del 80%". Comprobado
#: para todos los múltiplos de 5 hasta 200.000: no ocurre en ninguno, el
#: redondeo IEEE 754 cae siempre del lado bueno. Se deja en coma flotante
#: a propósito; `5*len(registros) < 4*len(actuales)` sería exacto por
#: construcción pero no arregla nada que esté roto.
UMBRAL_MERMA = 0.8


class LoteConIdDuplicado(ErrorIngesta):
    """El lote a cargar trae el mismo id más de una vez.

    `actuales` (el estado ya en la tabla) se fotografía una sola vez al
    principio de `cargar` y no se actualiza según se insertan filas dentro
    del mismo lote -- por eso una segunda aparición del mismo id no puede
    tratarse como "la versión que sustituye a la primera aparición": ambas
    parecerían id-nuevo a la vez, y la segunda insert chocaría contra el
    índice único parcial. No hay tampoco un criterio no ambiguo para
    decidir cuál de las dos apariciones es "la" entrante -- aceptar la
    segunda como si fuera una corrección de la primera fabricaría una
    versión con valid_from prácticamente idéntico al de la que sustituye,
    y escondería que el lote en sí está mal formado. `aplanar_regiones` ya
    trata un id repetido como error por el mismo motivo.
    """


class LoteVacio(ErrorIngesta):
    """El lote a cargar no trae ningún registro.

    Un lote vacío no es "no hay novedades": `cargar` interpreta la ausencia
    de un id como su retirada, así que aplicarlo tumbaría (valid_to = now())
    la fila actual de *todos* los ids de la tabla, devolvería un dict de
    contadores de aspecto normal y no lanzaría nada. `WHERE valid_to IS
    NULL` es lo que leen todos los joins de aguas abajo, de modo que la
    dimensión entera desaparecería del estado actual sin dejar señal de
    error; la siguiente ejecución la reinsertaría como `nuevos`, fabricando
    además un evento de versión que nunca ocurrió.

    Ninguna de las ocho taxonomías de BDNS está legítimamente vacía, y la
    fuente tiene tres modos de fallo que devuelven HTTP 200. Un lote vacío
    es por tanto un fallo de obtención, no una observación: se rechaza el
    lote entero en vez de aplicarlo, igual que `LoteConIdDuplicado` rechaza
    un lote mal formado. Es el gemelo en la capa de almacenamiento de "un
    conteo fallido nunca se dobla en una suma: es un estado de error
    explícito, no un cero".
    """


class JerarquiaRota(ErrorIngesta):
    """Tras aplicar el lote, la jerarquía de una dimensión que la tiene
    (`regiones`) queda incoherente: o bien alguna fila vigente tiene un
    `id_padre` que ya no tiene fila vigente a la que apuntar, o bien su
    `nivel` no cuadra con su `id_padre` -- una raíz con nivel distinto de
    0, o una fila cuyo nivel no es el de su padre más uno.

    `migraciones/0002_taxonomias.sql` deja `id_padre` sin FOREIGN KEY a
    propósito: con varias versiones por id no hay una única fila a la que
    apuntar sin ambigüedad -- ¿la vigente del padre?, ¿la que estaba
    vigente cuando se observó el hijo? Una FK exigiría elegir una de las
    dos y mentiría sobre la otra, así que la comprobación no puede vivir
    en el esquema y tiene que vivir aquí.

    `cargar` escribía `id_padre` y nunca lo leía: nada impedía que un lote
    tumbara un padre mientras sus hijos seguían vigentes, dejando un
    subárbol huérfano sin ningún error -- solo un dict de contadores de
    aspecto saludable. Toda agregación regional aguas abajo que haga JOIN
    contra el padre, o recorra el árbol, perdería esas filas o las
    mal-adjudicaría, en silencio. Con `nivel` pasaba lo mismo y peor: se
    escribía y no lo leía nadie ni aquí ni aguas abajo, así que ni
    siquiera hacía falta un lote raro para descuadrarlo.

    Por eso se comprueba el estado *resultante* -- la tabla tras el UPDATE
    de tombstoning, dentro de la misma transacción -- y no el lote
    entrante: validar solo la entrada detectaría un lote malformado, pero
    no un bug en el aplanador, en el propio tombstoning, o en cualquier
    otro punto que deje huérfano a un id que llegó bien formado."""


class LoteMenguado(ErrorIngesta):
    """El lote a cargar conserva menos filas vigentes de las que
    `UMBRAL_MERMA` permite frente a las que hay actualmente vigentes.

    `_verificar_lote_no_vacio` solo detecta el caso extremo, un lote
    completamente vacío. Uno que traiga 3 de las 21 filas de una tabla no
    está vacío, pero `cargar` interpreta la ausencia de un id como su
    retirada igual que si lo estuviera: tumbaría las 18 restantes,
    devolvería un dict de contadores de aspecto normal y no lanzaría nada.
    La siguiente ejecución las reinsertaría como `nuevos`, fabricando
    eventos de versión que nunca ocurrieron en un almacén cuya razón de
    ser es registrar solo los reales.

    Es el mismo fallo que motiva `LoteVacio` -- una fuente que devuelve una
    fracción de la tabla en vez de la tabla entera -- visto en un punto
    intermedio en vez de en el extremo. Se rechaza el lote entero, igual
    que en ese caso: dejar la dimensión desactualizada es preferible a
    dejarla vaciada.

    La cuenta es de supervivientes, no de llegadas, y por eso el mensaje
    distingue dos situaciones que un recuento de filas confunde: un lote
    demasiado pequeño para conservar lo suficiente, y un lote de tamaño
    perfectamente normal cuyos ids no son los que están vigentes. El
    segundo tumba la dimensión entera mientras el contador de filas dice
    que todo está bien; sin la distinción en el texto, un operador que
    leyera "21 registros frente a 21 vigentes" junto a un rechazo no
    podría entender qué ocurrió.

    **Qué hacer si la recodificación es real.** Si BDNS renumerase de
    verdad una dimensión entera, esta guarda la rechazaría una y otra vez
    y no hay bandera, variable de entorno ni parámetro para saltársela: la
    ausencia de escape es deliberada, porque lo que haría el escape sería
    dejar pasar también todos los vaciados accidentales futuros, que es
    exactamente el fallo contra el que se escribió la guarda. Y no puede
    haberlo automático: desde aquí, "la fuente renumeró todo" y "hemos
    pedido el endpoint equivocado, u otra vertical, o un 200 con el cuerpo
    de otra cosa" son el mismo dato -- un lote de ids desconocidos --, y
    solo una persona que compare contra lo publicado puede distinguirlos.

    Así que el juicio hay que hacerlo caso por caso; lo que sí es concreto
    es la forma de la salida. (1) Comprobar contra la fuente que la
    recodificación es real y completa, no una respuesta rara: pedir el
    endpoint a mano y contrastar ids y descripciones con lo almacenado.
    (2) Dejar registrada la decisión donde este proyecto registra las
    decisiones -- la spec de la dimensión y el commit que lleve la
    evidencia --, porque el evento "la fuente renumeró esta dimensión el
    día tal" es en sí mismo un hecho que un almacén de auditoría tiene que
    conservar; los tombstones por sí solos no lo explican. (3) Aplicarla
    como un cambio deliberado y revisado, no relajando `UMBRAL_MERMA`:
    bajar el umbral para que quepa un caso lo deja bajado para todos los
    demás.
    """


def _verificar_lote_no_vacio(tabla: str, registros: list[dict]) -> None:
    if not registros:
        raise LoteVacio(
            f"el lote de '{tabla}' viene vacío; no se aplica nada: un lote "
            f"vacío tumbaría la dimensión entera"
        )


def _verificar_lote_no_menguado(
    tabla: str, registros: list[dict], actuales: dict, ids_entrantes: set
) -> None:
    """Rechaza el lote si conserva menos de `UMBRAL_MERMA` de las filas
    vigentes. `ids_entrantes` es el conjunto de ids del lote, ya calculado
    por `cargar`; `_verificar_sin_ids_duplicados` ha corrido antes, así que
    su tamaño coincide con el número de registros."""
    supervivientes = len(ids_entrantes & set(actuales))
    if supervivientes >= UMBRAL_MERMA * len(actuales):
        return
    if len(registros) < UMBRAL_MERMA * len(actuales):
        detalle = f"trae {len(registros)} registros en total"
    else:
        detalle = (
            f"trae {len(registros)} registros, suficientes en número: la "
            f"merma no viene del tamaño del lote sino de que sus ids no "
            f"son los vigentes"
        )
    raise LoteMenguado(
        f"el lote de '{tabla}' conserva {supervivientes} de las "
        f"{len(actuales)} filas vigentes, por debajo del umbral de merma "
        f"({UMBRAL_MERMA:.0%}): {detalle}; no se aplica nada"
    )


def _ejemplos(filas: list, describir: Callable) -> str:
    """Los cinco primeros casos, en texto, con "..." si hay más."""
    texto = ", ".join(describir(*fila) for fila in filas[:5])
    return texto + ", ..." if len(filas) > 5 else texto


def _tabla_tiene_jerarquia(cur, tabla: str, tabla_sql: sql.Identifier) -> bool:
    """¿Tiene `tabla` columna `id_padre`? Se le pregunta al catálogo por la
    *misma relación* contra la que se acaba de escribir.

    Mirar si `id_padre` está en `registros[0]` -- que es lo que se hacía --
    funciona solo mientras el aplanador emita la clave también para las
    raíces, con valor None. En cuanto deje de emitir las claves nulas, el
    primer registro (una raíz) se queda sin ella y la puerta se apaga
    sola, sin señal: las filas siguen entrando con su `id_padre` correcto
    -- las raíces lo tenían nulo de todas formas --, pero ya no hay nada
    que compruebe huérfanos ni niveles, que es justo lo que la puerta
    decide. Una lista a mano de qué tablas llevan jerarquía tampoco sirve:
    es otra copia de la verdad, y se desfasa igual.

    Se resuelve con `to_regclass` sobre el identificador ya citado -- el
    mismo texto que compone la SQL de escritura -- y no con
    `information_schema.columns` filtrado por `current_schema()`. La razón
    no es solo "no mantener una lista a mano": es que la puerta tiene que
    resolver exactamente la tabla que resuelven las escrituras. Estas usan
    `sql.Identifier(tabla)` sin cualificar, así que las resuelve el
    `search_path`; `current_schema()` es solo el primer esquema de ese
    camino, y basta con que estas tablas vivan en otro esquema del
    `search_path` para que la consulta no las encuentre, devuelva False y
    apague la comprobación en silencio -- una versión más estrecha del
    mismo fallo que esta puerta existe para eliminar. `to_regclass` aplica
    la resolución del `search_path` igual que el motor al ejecutar el
    INSERT, así que no puede divergir por construcción.

    Si `to_regclass` no resuelve nada, no se responde "no lleva
    jerarquía": se lanza. Hoy es inalcanzable -- el SELECT de `actuales`
    habría fallado antes con UndefinedTable --, pero una puerta que no
    puede resolver su tabla no tiene derecho a afirmar que la tabla no
    tiene jerarquía, que es la respuesta que desactiva la comprobación.

    Es una consulta barata y las siete dimensiones planas se ahorran con
    ella la consulta de huérfanos, que sí es cara."""
    cur.execute(
        "SELECT to_regclass(%(rel)s), EXISTS ("
        "SELECT 1 FROM pg_attribute "
        "WHERE attrelid = to_regclass(%(rel)s) "
        "AND attname = 'id_padre' AND NOT attisdropped"
        ")",
        {"rel": tabla_sql.as_string(None)},
    )
    relacion, tiene_columna = cur.fetchone()
    if relacion is None:
        raise ValueError(
            f"no se puede resolver la tabla '{tabla}' en el search_path "
            f"para decidir si lleva jerarquía; sin resolverla no se puede "
            f"afirmar que no la lleve, y esa afirmación es la que apagaría "
            f"la comprobación"
        )
    return tiene_columna


def _verificar_jerarquia(cur, tabla: str, tabla_sql: sql.Identifier) -> None:
    """Comprueba, contra el estado ya escrito en `tabla` dentro de la
    transacción de `cargar`, dos cosas sobre las filas vigentes:

    1. Que toda fila con `id_padre` no nulo apunta a una fila vigente
       (nada de huérfanos).
    2. Que `nivel` es coherente con `id_padre`: toda raíz tiene `nivel`
       0, y toda fila con padre tiene el `nivel` del padre más uno.

    Lo segundo hace dos trabajos. Convierte `nivel` en un dato que se lee
    -- se escribía y no lo leía nadie, así que una fila podía pasar a ser
    raíz conservando su `nivel` anterior y quedar descrita a la vez como
    raíz y como hija de alguien -- y caza los ciclos como consecuencia:
    un ciclo pasa la comprobación de huérfanos (cada fila del ciclo tiene
    padre vigente) pero no puede tener `nivel` estrictamente creciente a
    lo largo del ciclo. Sin esto, un lote que convirtiera dos filas en un
    2-ciclo sin raíz se confirmaba en silencio y cualquier recorrido
    recursivo aguas abajo daría vueltas para siempre.

    Se llama solo para las dimensiones con jerarquía -- ver la llamada en
    `cargar` y `_tabla_tiene_jerarquia`.

    Se comprueba el estado resultante y no el lote entrante a propósito:
    ver el docstring de `JerarquiaRota`."""
    cur.execute(
        sql.SQL(
            "SELECT h.id, h.id_padre FROM {t} h "
            "WHERE h.valid_to IS NULL AND h.id_padre IS NOT NULL "
            "AND NOT EXISTS ("
            "SELECT 1 FROM {t} p WHERE p.id = h.id_padre AND p.valid_to IS NULL"
            ") ORDER BY h.id"
        ).format(t=tabla_sql)
    )
    huerfanos = cur.fetchall()
    if huerfanos:
        ejemplos = _ejemplos(
            huerfanos, lambda id_, id_padre: f"{id_} (id_padre {id_padre})"
        )
        raise JerarquiaRota(
            f"'{tabla}' queda con {len(huerfanos)} fila(s) huérfana(s) tras "
            f"este lote: su id_padre ya no tiene una fila vigente a la que "
            f"apuntar ({ejemplos})"
        )

    cur.execute(
        sql.SQL(
            "SELECT id, nivel FROM {t} "
            "WHERE valid_to IS NULL AND id_padre IS NULL AND nivel <> 0 "
            "ORDER BY id"
        ).format(t=tabla_sql)
    )
    raices_mal = cur.fetchall()
    if raices_mal:
        ejemplos = _ejemplos(raices_mal, lambda id_, nivel: f"{id_} (nivel {nivel})")
        raise JerarquiaRota(
            f"'{tabla}' queda con {len(raices_mal)} raíz/raíces vigente(s) "
            f"con nivel distinto de 0 tras este lote: sin id_padre pero "
            f"descrita como descendiente de alguien ({ejemplos})"
        )

    cur.execute(
        sql.SQL(
            "SELECT h.id, h.nivel, p.id, p.nivel FROM {t} h "
            "JOIN {t} p ON p.id = h.id_padre AND p.valid_to IS NULL "
            "WHERE h.valid_to IS NULL AND h.nivel <> p.nivel + 1 "
            "ORDER BY h.id"
        ).format(t=tabla_sql)
    )
    niveles_mal = cur.fetchall()
    if niveles_mal:
        ejemplos = _ejemplos(
            niveles_mal,
            lambda id_, nivel, id_padre, nivel_padre: (
                f"{id_} (nivel {nivel}, padre {id_padre} con nivel {nivel_padre})"
            ),
        )
        raise JerarquiaRota(
            f"'{tabla}' queda con {len(niveles_mal)} fila(s) vigente(s) cuyo "
            f"nivel no es el de su padre más uno tras este lote ({ejemplos})"
        )


def _verificar_sin_ids_duplicados(tabla: str, registros: list[dict]) -> None:
    vistos: set = set()
    for registro in registros:
        id_ = registro["id"]
        if id_ in vistos:
            raise LoteConIdDuplicado(
                f"el lote de '{tabla}' trae el id {id_} repetido"
            )
        vistos.add(id_)


def hash_contenido(registro: dict) -> str:
    """Hash sha256 (hex) del contenido de `registro`.

    La codificación es canónica -- claves ordenadas, sin espacio
    incidental -- para que el mismo registro hashee igual sin importar el
    orden de claves con el que llegó, y de forma estable entre ejecuciones
    y procesos.

    Cubre `registro` completo tal cual llega de la fuente, no solo las
    columnas que `_insertar` acaba persistiendo. Es a propósito: el hecho
    que se registra es "la fuente devolvió un contenido distinto", y eso
    puede ser cierto por un campo que ni siquiera se almacena todavía. La
    consecuencia es que un campo nuevo en la API -- aunque nunca se guarde
    -- puede producir una versión "modificada" cuyas columnas persistidas
    sean idénticas a las de la anterior.

    Excepción: `regiones`. Ahí lo que llega a esta función no es el
    registro tal cual lo devolvió la fuente, sino el nodo *derivado* que
    produce `bdns.aplanar_regiones` -- {id, descripcion, id_padre, nivel}
    --, porque el original viene anidado bajo `children` y contiene el
    subárbol entero. Hashear el nodo crudo haría que cualquier cambio en
    un descendiente marcase como "modificados" a todos sus ancestros. El
    precio es que un campo nuevo de la API en `regiones` no se nota aquí:
    `aplanar_regiones` lo habría descartado antes.
    """
    canonico = json.dumps(
        registro, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def _insertar(cur, tabla_sql: sql.Identifier, registro: dict, hash_: str, source_url: str) -> None:
    columnas = ["id", "descripcion", "content_hash", "source_url", "parser_version"]
    valores = [registro["id"], registro["descripcion"], hash_, source_url, PARSER_VERSION]
    for columna in _COLUMNAS_EXTRA:
        if columna in registro:
            columnas.append(columna)
            valores.append(registro[columna])
    cur.execute(
        sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            tabla_sql,
            sql.SQL(", ").join(sql.Identifier(c) for c in columnas),
            sql.SQL(", ").join(sql.Placeholder() for _ in columnas),
        ),
        valores,
    )


def _tombstonar(cur, tabla_sql: sql.Identifier, id_: int) -> None:
    cur.execute(
        sql.SQL("UPDATE {} SET valid_to = now() WHERE id = %s AND valid_to IS NULL").format(
            tabla_sql
        ),
        (id_,),
    )


def cargar(conn: psycopg.Connection, tabla: str, registros: list[dict], source_url: str) -> dict:
    """Aplica `registros` a `tabla` con versionado append-only, en una sola
    transacción. Ver docs/superpowers/specs/storage/05-versionado.md.

    - id ausente de la tabla -> se inserta como fila actual ("nuevos").
    - id presente con el mismo content_hash -> no se toca nada, ni
      siquiera ingested_at ("sin_cambios").
    - id presente con content_hash distinto -> se tumba la fila actual
      (valid_to = now()) y se inserta la nueva versión ("modificados").
    - id actual ausente del lote entrante -> se tumba, nunca se borra
      ("tombstones").

    Lanza LoteVacio si `registros` viene vacío, LoteConIdDuplicado si trae
    el mismo id dos veces, y LoteMenguado si *conserva* menos del
    `UMBRAL_MERMA` de las filas actualmente vigentes -- lo que se cuenta
    son los ids vigentes que el lote mantiene, no los registros que trae:
    ver el docstring de cada excepción.
    Las dos primeras comprobaciones no tocan la base de datos; la tercera
    sí necesita leer `actuales` para tener con qué comparar, pero tampoco
    escribe nada -- las tres lanzan antes de que el bucle de escritura
    llegue a ejecutarse, así que ninguna deja el lote a medio aplicar.

    Para las dimensiones con jerarquía (las que tienen columna `id_padre`;
    hoy solo `regiones`), lanza además JerarquiaRota si, tras aplicar el
    lote -- inserciones, tombstoning de modificados y tombstoning de
    desaparecidos --, alguna fila vigente queda con `id_padre` apuntando a
    una fila que ya no lo está, o con un `nivel` incoherente con su
    `id_padre` (raíz con nivel distinto de 0, o hija cuyo nivel no es el
    del padre más uno; esto último descarta también los ciclos). A
    diferencia de las tres anteriores, esta comprobación se hace *después*
    de escribir y *antes* del commit, dentro de la misma transacción: por
    eso un lote que la incumple deja la tabla intacta igual que los otros
    tres casos, pero por rollback en vez de por no haber escrito nada.

    Precondición: `conn.autocommit` debe ser False, igual que en
    `migraciones.aplicar` y por el mismo motivo -- el "en una sola
    transacción" de arriba depende de controlar la transacción
    explícitamente; en autocommit cada `execute` se confirma por su cuenta
    y un fallo a mitad de lote deja la tabla a medio aplicar sin avisar.
    """
    if conn.autocommit:
        raise ValueError(
            "cargar necesita una conexión con autocommit=False: "
            "el todo-o-nada del lote depende de controlar la transacción "
            "explícitamente"
        )
    _verificar_lote_no_vacio(tabla, registros)
    _verificar_sin_ids_duplicados(tabla, registros)

    tabla_sql = sql.Identifier(tabla)
    contadores = {"nuevos": 0, "modificados": 0, "sin_cambios": 0, "tombstones": 0}

    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("SELECT id, content_hash FROM {} WHERE valid_to IS NULL").format(
                    tabla_sql
                )
            )
            actuales = dict(cur.fetchall())
            # Los ids del lote se calculan una sola vez: los necesita la
            # guarda de merma (para contar supervivientes) antes de que el
            # bucle empiece, y luego el UPDATE de tombstoning.
            ids_entrantes = {registro["id"] for registro in registros}
            _verificar_lote_no_menguado(tabla, registros, actuales, ids_entrantes)

            for registro in registros:
                id_ = registro["id"]
                hash_ = hash_contenido(registro)

                if id_ not in actuales:
                    _insertar(cur, tabla_sql, registro, hash_, source_url)
                    contadores["nuevos"] += 1
                elif actuales[id_] == hash_:
                    contadores["sin_cambios"] += 1
                else:
                    _tombstonar(cur, tabla_sql, id_)
                    _insertar(cur, tabla_sql, registro, hash_, source_url)
                    contadores["modificados"] += 1

            # Todo id que estaba actual antes de este lote y no aparece en
            # él se tumba: BDNS no borra registros, así que su ausencia es
            # una observación (retirada, o corrección que cambió el id),
            # no una señal de que nunca existió. cur.rowcount da el
            # conteo exacto sin necesidad de iterar en Python.
            ids_desaparecidos = list(set(actuales) - ids_entrantes)
            cur.execute(
                sql.SQL(
                    "UPDATE {} SET valid_to = now() "
                    "WHERE valid_to IS NULL AND id = ANY(%s)"
                ).format(tabla_sql),
                (ids_desaparecidos,),
            )
            contadores["tombstones"] = cur.rowcount

            # Solo las dimensiones con jerarquía se comprueban (hoy,
            # únicamente `regiones`), y quien lo decide es la propia
            # tabla contra la que se acaba de escribir: si tiene columna
            # `id_padre`, se comprueba. Mirar la forma del lote apagaría
            # la comprobación justo cuando más falta hace -- ver
            # `_tabla_tiene_jerarquia`.
            if _tabla_tiene_jerarquia(cur, tabla, tabla_sql):
                _verificar_jerarquia(cur, tabla, tabla_sql)
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return contadores


def cargar_todas(
    conn: psycopg.Connection,
    cliente: Cliente,
    al_completar: Callable[[str, dict], None] | None = None,
) -> dict[str, dict]:
    """Trae y carga las 8 taxonomías de `bdns.TAXONOMIAS`, en orden y
    secuencialmente (nada de concurrencia contra la API). `regiones` llega
    como árbol y se aplana con `bdns.aplanar_regiones` antes de cargarla;
    el resto ya son la lista plana que `cargar` espera.

    El `source_url` que se guarda es la URL *efectiva* que devolvió
    `traer_taxonomia` -- la que se pidió de verdad, con `vpd=GE` --, no
    `url_taxonomia(nombre)`, que lo omite y describiría otra petición.

    Si se pasa, `al_completar(tabla, contadores)` se llama según cada tabla
    termina, no al final: `cargar` confirma por tabla, así que lo cargado
    antes de un fallo es estado real y duradero, y un informe que solo se
    emite al final se lo lleva por delante la excepción. Saber qué llegó a
    aplicarse es el objeto mismo de un sistema auditable.

    Devuelve el dict de contadores de `cargar` por nombre de tabla.
    """
    resultados = {}
    for nombre in bdns.TAXONOMIAS:
        datos, url_efectiva = bdns.traer_taxonomia(cliente, nombre)
        registros = bdns.aplanar_regiones(datos) if nombre == "regiones" else datos
        contadores = cargar(conn, nombre, registros, url_efectiva)
        resultados[nombre] = contadores
        if al_completar is not None:
            al_completar(nombre, contadores)
    return resultados


def _main() -> None:
    """Punto de entrada: aplica migraciones pendientes y carga las 8
    taxonomías contra la base configurada en BOE_AGENT_DSN. Un script, no
    un CLI: sin argparse, sin opciones."""
    conn = conectar()
    try:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        with Cliente() as cliente:
            # Se informa de cada tabla según termina, no todas al final:
            # `cargar` confirma por tabla, así que si la quinta falla, las
            # cuatro anteriores son estado real y duradero. Con el bucle de
            # impresión al final, la excepción atravesaba el `finally` y el
            # operador no llegaba a enterarse de ninguna de ellas.
            cargar_todas(
                conn,
                cliente,
                al_completar=lambda tabla, contadores: print(f"{tabla}: {contadores}"),
            )
    finally:
        conn.close()


if __name__ == "__main__":
    _main()
