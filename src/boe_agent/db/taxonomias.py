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

from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.fuentes import bdns
from boe_agent.red.cliente import Cliente

#: Se guarda junto a cada fila cargada para poder saber, en retrospectiva,
#: qué versión de esta lógica produjo esa fila.
PARSER_VERSION = "taxonomias/1"

#: Columnas extra que puede llevar un registro, además de id/descripcion.
#: Solo `regiones` las trae hoy; una tabla sin estas claves en sus
#: registros simplemente no las inserta.
_COLUMNAS_EXTRA = ("id_padre", "nivel")

#: Se rechaza un lote que conserve menos filas vigentes que esta proporción de
#: las que hay vigentes. Una proporción y no un suelo por tabla: un suelo fijo
#: es una segunda copia de la verdad que se desfasa según BDNS crece. Con la
#: tabla vacía el umbral vale cero, así que la primera carga no es un caso
#: especial.
#:
#: Lo que se mide es la *supervivencia* --cuántos ids vigentes siguen en el
#: lote--, no su tamaño: 21 registros con ids 101..121 frente a 21 vigentes con
#: ids 1..21 cumple `21 >= 0.8 * 21` y tumba las 21 filas, que es justo el
#: vaciado silencioso que esta guarda impide.
#:
#: La comparación es en coma flotante y 0.8 no es 4/5 exacto en binario
#: (`0.8*6` da 4.800000000000001). Importaría si `0.8*n` cayera justo por
#: encima de un entero, rechazando un lote exactamente en el 80%. Comprobado
#: para todos los múltiplos de 5 hasta 200.000: el redondeo IEEE 754 cae
#: siempre del lado bueno.
UMBRAL_MERMA = 0.8


class LoteConIdDuplicado(ErrorIngesta):
    """El lote a cargar trae el mismo id más de una vez.

    Se lanza en `cargar`, antes de escribir nada: no hay forma no ambigua de
    decidir cuál de las dos apariciones es "la" entrante, y tratar la segunda
    como corrección escondería que el lote está mal formado.
    """


class LoteVacio(ErrorIngesta):
    """El lote a cargar no trae ningún registro.

    Se lanza en `cargar`, antes de escribir nada: un lote vacío tumbaría
    (como retirada) la fila vigente de todos los ids de la dimensión. La
    fuente tiene modos de fallo que devuelven HTTP 200 vacío, así que esto es
    un fallo de obtención, no una observación real.
    """


class JerarquiaRota(ErrorIngesta):
    """Tras aplicar el lote, la jerarquía de una dimensión que la tiene
    (`regiones`) queda incoherente: una fila vigente con `id_padre` sin fila
    vigente a la que apuntar, o con `nivel` que no cuadra con su padre.

    Se lanza en `cargar`, sobre el estado *resultante* tras escribir, dentro
    de la misma transacción -- `id_padre` no lleva FOREIGN KEY (ver
    `migraciones/0002_taxonomias.sql`) porque con versionado no hay una única
    fila del padre a la que apuntar sin ambigüedad.
    """


class LoteMenguado(ErrorIngesta):
    """El lote a cargar conserva menos filas vigentes de las que
    `UMBRAL_MERMA` permite frente a las que hay actualmente vigentes.

    Se lanza en `cargar` cuando el lote no está vacío pero sus ids no son
    (en su mayoría) los vigentes -- el mismo riesgo que `LoteVacio` visto a
    medio camino: tumbar la dimensión con contadores de aspecto normal. No
    hay forma de saltarse esta guarda: una recodificación real de la fuente
    se aplica subiendo `UMBRAL_MERMA` deliberadamente, no relajándola para
    este caso.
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

    Mirar si `id_padre` está en `registros[0]` --lo que se hacía-- sólo
    funciona mientras el aplanador emita la clave también para las raíces, con
    valor None. En cuanto dejara de emitir las claves nulas, el primer registro
    (una raíz) se queda sin ella y la puerta se apaga sola y sin señal. Una
    lista a mano de qué tablas llevan jerarquía es otra copia de la verdad, y
    se desfasa igual.

    Se usa `to_regclass` sobre el identificador ya citado --el mismo texto que
    compone la SQL de escritura-- y no `information_schema.columns` filtrado
    por `current_schema()`, porque la puerta tiene que resolver exactamente la
    tabla que resuelven las escrituras. Éstas usan `sql.Identifier(tabla)` sin
    cualificar, así que las resuelve el `search_path`; `current_schema()` es
    sólo su primer esquema, y bastaría con que estas tablas vivieran en otro
    para que la consulta no las encontrara, devolviera False y apagara la
    comprobación en silencio. `to_regclass` aplica la misma resolución que el
    motor al ejecutar el INSERT, así que no puede divergir por construcción.

    Si `to_regclass` no resuelve nada se lanza, en vez de responder "no lleva
    jerarquía". Hoy es inalcanzable --el SELECT de `actuales` habría fallado
    antes con `UndefinedTable`--, pero una puerta que no puede resolver su
    tabla no tiene derecho a dar la respuesta que desactiva la comprobación.

    Es barata, y las siete dimensiones planas se ahorran con ella la consulta
    de huérfanos, que sí es cara."""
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

    Lo segundo hace dos trabajos: convierte `nivel` en un dato que se lee --se
    escribía y no lo leía nadie, así que una fila podía pasar a raíz
    conservando su `nivel` anterior y quedar descrita a la vez como raíz y como
    hija-- y caza los ciclos de paso, porque un ciclo pasa la comprobación de
    huérfanos (cada fila tiene padre vigente) pero no puede tener `nivel`
    estrictamente creciente a lo largo del ciclo. Sin esto, un lote que
    convirtiera dos filas en un 2-ciclo se confirmaba en silencio y cualquier
    recorrido recursivo daría vueltas para siempre.

    Sólo para las dimensiones con jerarquía; el estado que se comprueba es el
    resultante y no el lote entrante -- ver `JerarquiaRota`."""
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

    Cubre `registro` completo tal cual llega de la fuente, no sólo las columnas
    que `_insertar` persiste: el hecho que se registra es "la fuente devolvió
    un contenido distinto", y eso puede ser cierto por un campo que todavía no
    se almacena. La consecuencia es que un campo nuevo en la API puede producir
    una versión "modificada" cuyas columnas persistidas sean idénticas.

    Excepción: `regiones`, donde lo que llega es el nodo *derivado* de
    `bdns.aplanar_regiones` ({id, descripcion, id_padre, nivel}) y no el
    original, que viene anidado bajo `children` con el subárbol entero --
    hashear el crudo marcaría como "modificados" a todos los ancestros de
    cualquier cambio. El precio: un campo nuevo de la API en `regiones` no se
    nota aquí, porque `aplanar_regiones` ya lo descartó.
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

    Lanza `LoteVacio` si `registros` viene vacío, `LoteConIdDuplicado` si trae
    el mismo id dos veces, y `LoteMenguado` si *conserva* menos del
    `UMBRAL_MERMA` de las filas vigentes (se cuentan los ids vigentes que el
    lote mantiene, no los registros que trae). Las tres lanzan antes de que el
    bucle de escritura se ejecute, así que ninguna deja el lote a medio
    aplicar; la tercera lee `actuales` para comparar, pero tampoco escribe.

    Para las dimensiones con jerarquía (hoy sólo `regiones`) lanza además
    `JerarquiaRota` si, tras aplicar el lote, alguna fila vigente queda con
    `id_padre` apuntando a una fila que ya no lo está, o con un `nivel`
    incoherente (raíz con nivel distinto de 0, o hija cuyo nivel no es el del
    padre más uno, lo que descarta también los ciclos). Ésta se comprueba
    *después* de escribir y *antes* del commit, en la misma transacción: un
    lote que la incumple deja la tabla intacta igual que los otros tres casos,
    pero por rollback en vez de por no haber escrito.

    Precondición: `conn.autocommit` debe ser False, igual que en
    `migraciones.aplicar` -- el todo-o-nada depende de controlar la transacción
    explícitamente, y en autocommit un fallo a mitad de lote deja la tabla a
    medio aplicar sin avisar.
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

            # Quien decide si hay jerarquía es la propia tabla contra la que
            # se acaba de escribir: si tiene `id_padre`, se comprueba. Mirar
            # la forma del lote apagaría la comprobación justo cuando más
            # falta hace -- ver `_tabla_tiene_jerarquia`.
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

    `al_completar(tabla, contadores)`, si se pasa, se llama según cada tabla
    termina y no al final: `cargar` confirma por tabla, así que lo cargado
    antes de un fallo es estado real y duradero, y un informe emitido sólo al
    final se lo lleva por delante la excepción.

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


#: La tabla de la taxonomía de instrumentos de ayuda. Se compone con
#: `sql.Identifier`, el hábito de esta base de código, aunque hoy sea
#: constante.
TABLA_INSTRUMENTOS = "instrumentos"


def instrumentos_vigentes(conn: psycopg.Connection) -> list[tuple[int, str]]:
    """Las filas vigentes (`valid_to IS NULL`) de la taxonomía
    `instrumentos`, en la forma `(id, descripcion)` que
    `parseo.concesiones.indice_de_instrumentos` espera.

    Transacción: del llamante. No sale a la red.

    Por qué vive aquí: la tabla es de este módulo. La consulta nació en
    `comandos/proyeccion` porque aquí sólo había escritura, y un `SELECT` que
    nombra una tabla ajena es el nombre de esa tabla escrito dos veces."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT id, descripcion FROM {t} WHERE valid_to IS NULL").format(
                t=sql.Identifier(TABLA_INSTRUMENTOS)
            )
        )
        return cur.fetchall()
