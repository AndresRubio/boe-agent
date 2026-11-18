"""L0 de concesiones de BDNS: una fila por página HTTP, append-only.

Capa `db/`. Es una capa de **redacción**, no los bytes crudos: el filtro de
personas físicas corre en el borde de ingesta y aquí sólo llegan las
organizaciones supervivientes, re-serializadas por nosotros. No detecta
cambios entre días ni parsea a L1.

Invariantes:
- Ninguna persona física de BDNS llega a disco, en ninguna capa.
- `content_hash` es el sha256 de *nuestra* serialización, no de lo que mandó
  el servidor: `serializar_canonico` tiene que ser determinista y la columna
  tiene que ser `text`.
- Repetir el `source_url` de una fila devuelve más registros de los que la
  fila contiene; la divergencia es deliberada, el url reproduce la petición
  y no el contenido almacenado.

Spec: `docs/superpowers/specs/ingestion/07-layers.md`.
"""

import json
from collections.abc import Collection
from datetime import datetime
from typing import TYPE_CHECKING, NamedTuple

import psycopg
from psycopg import sql

from boe_agent.dominio.canonico import hash_canonico, serializar_canonico
from boe_agent.dominio.errores import ErrorIngesta, ParadaDura
from boe_agent.fuentes import bdns

#: `serializar_canonico`/`hash_canonico` se re-exportan desde
#: `dominio.canonico` --por `import`, no reimplementación-- porque otros
#: ficheros se refieren a ellas por este módulo. El resto de este fichero las
#: llama sin cualificar, así que un `monkeypatch` sobre él las intercepta.

#: Versiona la lógica --filtro y serializador incluidos-- que produjo esos
#: bytes. Si el serializador cambiase, todas las páginas parecerían corregidas
#: a la vez; esta columna distingue ese caso de una corrección de la fuente.
PARSER_VERSION = "concesiones_l0/1"

#: El valor de la columna `fuente`. El BOE **no comparte esta tabla**: vive en
#: `l0_documentos`, porque los granos son irreconciliables y las convenciones
#: de almacenamiento, opuestas. Las dos fuentes no se suman nunca.
FUENTE_BDNS = "bdns"

#: `pageSize=10000` está honrado y medido: recorta el peor día de 2.148
#: páginas a 215. Los tests bajan a 200 para ejercitar la paginación de
#: verdad con un día pequeño.
PAGE_SIZE_POR_DEFECTO = 10000

#: Se compone con `sql.Identifier` porque los tests la sustituyen para
#: reproducir el fallo de la columna `jsonb`. **Pública**: el modo de sólo
#: lectura de `barrido` comprueba que la tabla existe sin crearla, y para eso
#: hay que nombrarla desde fuera.
TABLA = "l0_paginas"

#: Las CHECK que describen una **anomalía de la fuente**: la respuesta trajo
#: más filas de las que se pidieron, o más de las que declara la ventana. Son
#: fallos esperados de una API que descarta en silencio los parámetros que no
#: reconoce, así que se traducen a `PaginaIncoherente`.
_CHECKS_DE_LA_FUENTE = frozenset(
    {
        # Más filas de las que se pidieron en el `pageSize`.
        "l0_paginas_cabe_en_su_pagina",
        # Más filas en una página que registros declara la ventana entera.
        "l0_paginas_no_excede_la_ventana",
        # Un `totalElements` negativo. `_leer_sobre` comprueba que sea un
        # entero, no que tenga sentido, así que llega hasta aquí.
        "l0_paginas_total_elements_no_negativo",
    }
)

#: Las que sólo puede violar **este módulo**. Suben crudas, fuera de
#: `ErrorIngesta`: el `except ErrorIngesta` del orquestador significa "la
#: fuente devolvió algo raro, anótalo y sigue", y un hash roto entrando por
#: esa puerta se saltaría la página mientras el proceso continúa estropeado.
_CHECKS_DE_ESTE_CODIGO = frozenset(
    {
        "l0_paginas_pagina_no_negativa",
        # `page_size` lo valida `recorrer_dia` antes de pedir nada.
        "l0_paginas_page_size_positivo",
        "l0_paginas_registros_no_negativos",
        "l0_paginas_descartados_no_negativos",
        "l0_paginas_pagina_no_vacia",
        "l0_paginas_hash_es_sha256_hex",
        # `0015`. La ventana no viene de la fuente: la escribe `barrido`
        # con `dia.isoformat()`, así que una ventana mal formada es un
        # fallo de quien llama.
        "l0_paginas_ventana_es_fecha_iso",
    }
)

#: El `fetched_at` más nuevo de las observaciones de una ventana (cualquier
#: `page_size`) que declaran un `total_elements` distinto de uno dado: el
#: instante del último cambio de total de la ventana, visto desde ese total;
#: NULL si ninguna declara otro. Parámetros: fuente, endpoint, ventana, total.
#: **Una sola definición**: la leen `guardar_pagina` (para no dar por
#: `sin_cambios` una página que quedó atrás de un cambio de total) y
#: `_recorte_vigente` (para negarse a leerla), y la copia SQL de `0043`
#: (`recorte_l0`) la repite en su propio dialecto. Si divergen, la vista y el
#: código contarían ventanas distintas.
_ULTIMO_CAMBIO_DE_TOTAL = (
    "SELECT max(fetched_at) FROM {t} "
    "WHERE fuente = %s AND endpoint = %s AND ventana = %s "
    "AND total_elements <> %s"
)

#: Nombre del contador de `comandos.ingesta_de_un_dia.ingerir_dia` para cada
#: estado que devuelve
#: `guardar_pagina`. Explícito para que un estado nuevo no se convierta en un
#: KeyError en mitad de una descarga larga.
CONTADOR = {
    "nueva": "nuevas",
    "sin_cambios": "sin_cambios",
    "modificada": "modificadas",
    "recontada": "recontadas",
    "redeclarada": "redeclaradas",
}


class PaginaIncoherente(ErrorIngesta):
    """La fila que se iba a escribir incumple una de las restricciones que
    `l0_paginas` impone sobre sí misma **y que la fuente puede violar**.

    Por qué: "la fuente devolvió más filas de las que se le pidieron" es un
    fallo esperado de esta API, no un error de programación, y el orquestador
    tiene que poder capturarlo con el mismo `except ErrorIngesta` que todo lo
    demás. Un CHECK sin clasificar sube crudo: es la dirección segura."""


class CoberturaIrreconciliable(ErrorIngesta):
    """No se puede declarar la cobertura de una ventana, así que no se
    declara ningún número.

    Cinco situaciones lo provocan:

    1. **La ventana no tiene ninguna observación.** "No la he ingerido" y "no
       tiene registros" son cosas distintas, y un 0 confiado las confunde.
    2. **Las páginas del recorte vigente declaran `total_elements` distintos**:
       conviven observaciones de dos estados de la fuente.
    3. **La suma de las páginas no llega (o se pasa) al `total_elements`
       declarado**, que es lo que deja un día a medias: se pidieron unas
       páginas y las demás no.
    4. **La observación más nueva queda más allá del final que ella misma
       declara** (`pagina * page_size >= total_elements`): la fuente se
       contradice, y se rechaza aunque el recorte, ignorándola, cuadrase.
    5. **Una página del recorte es anterior al último cambio de total de la
       ventana**: otra observación declaró un total distinto después de
       escribirse ella, así que el recorrido que fijó el total vigente no la
       alcanzó. Es el día que encoge y vuelve a crecer con el recorrido cortado:
       la página vieja, más allá del final mientras el día era pequeño, declara
       otra vez el total recuperado y cuadraría con registros de antes del
       encogimiento (diseño B6 §2.1, la revisión de puerta, N-2).

    Qué se cura re-paginando: un día que **crece** vuelve a cuadrar, porque
    `guardar_pagina` compara también el total declarado. Un día que **encoge
    perdiendo una página entera** también: su observación vieja queda más allá
    del final que declara la observación más nueva, así que el recorte no la
    lee (diseño B6 §2.1). Y un día que encoge y **vuelve a crecer**: el
    recorrido completo re-observa cada página que alcanza, también la que vuelve
    idéntica (`guardar_pagina`), y el recorte las lee todas. L0 no borra ni
    caduca nada, y no hace falta.

    Por qué: toda cifra publicada tiene que poder declarar su propia cobertura,
    así que cuando lo almacenado no cuadra contra el universo que la fuente
    declaró lo correcto es negarse, no devolver la suma de lo que haya.
    """


class ContenidoAlterado(ParadaDura):
    """Lo que Postgres devuelve para `contenido` no son los bytes que se
    hashearon.

    Cubre también el otro modo de que la fila no se describa a sí misma: que
    `registros` no coincida con el número de elementos de `contenido`. Es la
    columna que suma la cobertura publicada, así que una fila que diga 291
    conteniendo 290 desplaza un número publicado sin romper nada más.

    La forma verosímil de romperlo es cambiar la columna a `jsonb`, que
    reordena claves y descarta el espacio insignificante: devuelve un JSON
    equivalente pero no los mismos bytes, y en silencio -- la comparación de
    "sin cambios" sigue dando bien, porque compara contra el hash almacenado.

    Por qué: la afirmación central de L0 es que `content_hash` es el sha256 de
    `contenido`, y de ella depende que un arreglo del parser se reproduzca
    desde L0 sin red. Se comprueba contra el estado *resultante* y dentro de la
    misma transacción, al coste de un SELECT por página."""


class PersonaFisicaEnL0(ParadaDura):
    """Una página a punto de escribirse contiene una persona física.

    El filtro vive en la fuente (`bdns.filtrar_personas_fisicas`); esta guarda
    comprueba, ya en el borde de persistencia, que efectivamente corrió. Lo
    que **no** cubre: comparte predicado con el filtro, así que no detectaría
    que la *definición* de persona física sea errónea.

    Por qué se mira el texto ya serializado y no la lista de entrada: la
    propiedad protegida es "esto no llega a disco", así que hay que mirar
    exactamente lo que iría a disco. Una guarda que valida una cosa mientras se
    escribe otra no es una guarda.
    """


def _verificar_sin_personas_fisicas(canonico: str, ventana: str, pagina: int) -> None:
    """Relee el texto que está a punto de escribirse y comprueba que no
    queda ninguna persona física. Lanza `PersonaFisicaEnL0`, que nombra la
    ventana, la página y la posición (desde 0, como `cuarentena.posicion`)
    del primer registro que lo es, y ningún valor suyo; no escribe nada.

    Por qué relee en vez de mirar la lista recibida: lo que se escribe es el
    texto, así que si la serialización y la lista llegaran a diferir, lo que
    importa es el texto. Por qué el mensaje no lleva el registro: acaba en
    `cola_de_trabajo.ultimo_error` y en las trazas, así que no puede llevar
    lo que la guarda protege; las coordenadas bastan para encontrarlo."""
    for posicion, registro in enumerate(json.loads(canonico)):
        # es_persona_fisica lanza BeneficiarioAusente si el campo no está
        # o no es texto; también aquí se falla cerrado.
        if bdns.es_persona_fisica(registro):
            raise PersonaFisicaEnL0(
                f"la página {pagina} de la ventana {ventana} lleva al menos "
                f"un beneficiario enmascarado, el primero en la posición "
                f"{posicion} (desde 0), a punto de escribirse en L0: el filtro "
                f"de alcance no se ha aplicado; no se escribe nada"
            )


def _verificar_ida_y_vuelta(
    cur,
    id_fila: int,
    canonico: str,
    hash_: str,
    registros: int,
    ventana: str,
    pagina: int,
) -> None:
    """Relee la fila recién insertada y comprueba que `contenido` vuelve
    byte a byte como se escribió. Lanza `ContenidoAlterado`.

    Por qué se recalcula el hash sobre lo leído y no basta con comparar el
    texto: lo que hay que sostener no es "el texto se parece", sino "sha256 de
    lo almacenado == content_hash almacenado", que es la afirmación de la que
    depende todo lo que lea L0 después."""
    cur.execute(
        sql.SQL(
            "SELECT contenido, content_hash, registros FROM {t} WHERE id = %s"
        ).format(t=sql.Identifier(TABLA)),
        (id_fila,),
    )
    leido, hash_leido, registros_leidos = cur.fetchone()
    if not isinstance(leido, str):
        raise ContenidoAlterado(
            f"la página {pagina} de {ventana} vuelve de la base de datos "
            f"como {type(leido).__name__} y no como texto: la columna "
            f"'contenido' no está guardando bytes, sino un valor "
            f"reinterpretado (¿jsonb?), así que el hash registrado no "
            f"describe lo almacenado"
        )
    if leido != canonico or hash_canonico(leido) != hash_leido or hash_leido != hash_:
        raise ContenidoAlterado(
            f"la página {pagina} de {ventana} no vuelve como se escribió: "
            f"el sha256 de lo almacenado es {hash_canonico(leido)} y el "
            f"content_hash registrado es {hash_leido}"
        )
    # `registros` es la cifra que suma la cobertura publicada, así que se
    # cuenta sobre lo leído de la base y no sobre la lista de entrada: una
    # fila que afirme 291 conteniendo 290 desplaza un número publicado.
    almacenados = len(json.loads(leido))
    if almacenados != registros_leidos or registros_leidos != registros:
        raise ContenidoAlterado(
            f"la página {pagina} de {ventana} dice tener "
            f"{registros_leidos} registros y su contenido almacenado trae "
            f"{almacenados} (se escribieron {registros}): la columna que "
            f"suma la cobertura no describe lo que hay en la fila"
        )


def guardar_pagina(
    conn: psycopg.Connection,
    *,
    fuente: str,
    endpoint: str,
    ventana: str,
    page_size: int,
    pagina: int,
    total_elements: int,
    registros: list[dict],
    descartados: int,
    source_url: str,
) -> str:
    """Guarda una página en L0 y confirma. Devuelve su estado:

    - `"nueva"`: no había ninguna observación previa de esta página.
    - `"sin_cambios"`: la última observación coincide en contenido, en
      número de descartes **y** en el total declarado de la ventana, y ninguna
      otra observación de la ventana declaró un total distinto después de ella.
      **No se emite ninguna escritura**, ni siquiera para tocar `fetched_at`.
    - `"modificada"`: el contenido cambió; se añade una observación nueva y
      la anterior se conserva intacta.
    - `"recontada"`: el contenido es idéntico pero el número de personas
      físicas descartadas no. También añade una observación.
    - `"redeclarada"`: el contenido y los descartes son idénticos, y lo
      único que ha cambiado es el `total_elements` que la fuente declara
      para la **ventana entera**, o que la ventana declaró otro total después
      de la última observación de esta página y ahora vuelve a declarar el
      mismo. También añade una observación.

    Lanza `PersonaFisicaEnL0` si el texto a escribir no está filtrado,
    `PaginaIncoherente` si la fila viola una CHECK que la fuente puede violar,
    `ContenidoAlterado` si lo almacenado no vuelve como se escribió, y
    `ValueError` si `conn.autocommit` es True.

    **La comparación mira las tres cosas** --contenido, descartes y total
    declarado-- y no sólo el hash. `registros_descartados` es la cifra de
    cobertura que se publica por día; `total_elements` no describe esta página
    sino la ventana, así que una página que no se mueve lo dejaría envejecer
    aunque el día sí se haya movido, y entonces `cobertura` --que exige que
    todas las páginas declaren el mismo-- no vuelve a cuadrar nunca. El coste
    de mirarlo: re-paginar un día que creció escribe una observación de cada
    página, hasta 215 en el peor día, pero luego converge a `sin_cambios`.

    Los cinco estados son cinco hechos distintos, y cuando cambia más de una
    cosa manda la afirmación más fuerte --contenido, luego descartes, luego
    total declarado--: decir `redeclarada` de una página cuyo contenido también
    cambió escondería la corrección.

    **El segundo caso de `redeclarada` es el del día que encoge y vuelve a
    crecer** (diseño B6 §2.1, la revisión de puerta, N-2): una página que quedó
    más allá del final mientras el día era pequeño conserva su observación
    antigua, que ya declaraba el total recuperado. Compararla sólo consigo misma
    la daría por `sin_cambios`, y su `fetched_at`, anterior al cambio de total,
    haría que `_recorte_vigente` se negase para siempre por mucho que el día se
    re-paginase. Así un recorrido que cambia el total re-observa **todas** las
    páginas que alcanza, que es lo que la regla del recorte da por supuesto. Una
    sola consulta, la misma que lee la última observación, trae el instante de
    ese cambio (`_ULTIMO_CAMBIO_DE_TOTAL`).

    Transacción: commitea por dentro -- una página, un commit --, y hace
    `rollback` tanto en el camino `sin_cambios` como ante cualquier excepción.

    Por qué: L0 es inmutable y append-only, sin `valid_to`; una corrección de
    la fuente añade una fila y BDNS sólo enseña el presente, así que esas filas
    son el único sitio donde queda constancia de que el dato cambió. Y un fallo
    a mitad de día deja un día parcial que la siguiente ejecución completa, en
    vez de una transacción abierta a lo largo de 215 peticiones.
    """
    if conn.autocommit:
        raise ValueError(
            "guardar_pagina necesita una conexión con autocommit=False: "
            "el commit por página depende de controlar la transacción "
            "explícitamente"
        )

    canonico = serializar_canonico(registros)
    # Antes de tocar la base de datos: si la guarda salta, no hay nada
    # escrito que deshacer.
    _verificar_sin_personas_fisicas(canonico, ventana, pagina)
    hash_ = hash_canonico(canonico)

    try:
        with conn.cursor() as cur:
            # La última observación de *esta* página. El desempate por `id`
            # descendente hace falta: `now()` es el instante de inicio de la
            # transacción, así que dos observaciones podrían compartir
            # `fetched_at` y "la última" quedaría sin definir. Con ella, el
            # instante del último cambio de total de la ventana respecto del que
            # se declara ahora, en la misma consulta: es la ruta de cada página
            # sin cambios de cada barrido y no merece una ida más a la base.
            cur.execute(
                sql.SQL(
                    "SELECT content_hash, registros_descartados, "
                    "total_elements, fetched_at, ("
                    + _ULTIMO_CAMBIO_DE_TOTAL
                    + ") FROM {t} "
                    "WHERE fuente = %s AND endpoint = %s AND ventana = %s "
                    "AND page_size = %s AND pagina = %s "
                    "ORDER BY fetched_at DESC, id DESC LIMIT 1"
                ).format(t=sql.Identifier(TABLA)),
                (
                    fuente, endpoint, ventana, total_elements,
                    fuente, endpoint, ventana, page_size, pagina,
                ),
            )
            anterior = cur.fetchone()

            if anterior is not None:
                (
                    hash_anterior,
                    descartados_anterior,
                    total_anterior,
                    visto_anterior,
                    ultimo_cambio,
                ) = anterior
                # Las tres columnas que deciden si hay algo que escribir:
                # dejar fuera cualquiera deja envejecer en disco una cifra
                # que alguien publica. Y una cuarta cosa: que la última
                # observación de esta página no sea anterior a un cambio de
                # total de la ventana (la página que el recorrido de un día
                # que encogió no alcanzó). Ver el docstring.
                if (
                    hash_anterior == hash_
                    and descartados_anterior == descartados
                    and total_anterior == total_elements
                    and (ultimo_cambio is None or ultimo_cambio <= visto_anterior)
                ):
                    # Cero escrituras: `fetched_at` está en el grano, así que
                    # un INSERT de más pasaría inadvertido y movería la fecha
                    # de observación de un dato que nadie ha vuelto a mirar.
                    # El rollback cierra la transacción de sólo lectura.
                    conn.rollback()
                    return "sin_cambios"

            cur.execute(
                sql.SQL(
                    "INSERT INTO {t} "
                    "(fuente, endpoint, ventana, page_size, pagina, "
                    "total_elements, contenido, content_hash, registros, "
                    "registros_descartados, source_url, parser_version) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "RETURNING id"
                ).format(t=sql.Identifier(TABLA)),
                (
                    fuente,
                    endpoint,
                    ventana,
                    page_size,
                    pagina,
                    total_elements,
                    canonico,
                    hash_,
                    len(registros),
                    descartados,
                    source_url,
                    PARSER_VERSION,
                ),
            )
            fila = cur.fetchone()
            assert fila is not None  # un INSERT ... VALUES ... RETURNING devuelve siempre su fila
            (id_fila,) = fila
            _verificar_ida_y_vuelta(
                cur, id_fila, canonico, hash_, len(registros), ventana, pagina
            )
    except psycopg.errors.CheckViolation as exc:
        conn.rollback()
        # Sólo las anomalías de la fuente entran en la jerarquía de errores
        # esperados. Un CHECK sin clasificar sube crudo: ante la duda, que
        # se vea.
        if exc.diag.constraint_name not in _CHECKS_DE_LA_FUENTE:
            raise
        raise PaginaIncoherente(
            f"la página {pagina} de la ventana {ventana} (page_size "
            f"{page_size}, {len(registros)} registros y {descartados} "
            f"descartes sobre un total declarado de {total_elements}) "
            f"no cuadra con lo que se le pidió a la fuente ni con lo que "
            f"la fuente declara: {exc.diag.constraint_name}"
        ) from exc
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    if anterior is None:
        return "nueva"
    # De la afirmación más fuerte a la más débil: decir "recontada" de una
    # página cuyo contenido también cambió escondería la corrección detrás
    # del recuento.
    if hash_anterior != hash_:
        return "modificada"
    if descartados_anterior != descartados:
        return "recontada"
    return "redeclarada"


class _FilaDePrefijo(NamedTuple):
    """Lo que hace falta de cada página almacenada para decidir si un día
    se puede reanudar. Ver `reanudacion_almacenada`.

    Por qué: los nombres son los de las columnas y la lista del `SELECT` se
    arma con `_fields`, así que la columna que se pide con el nombre
    `registros` es la que ese nombre designa. `contenido` no está --sería
    traerse gigabytes para no mirarlos--; `content_hash` sí, que es lo que se
    compara."""

    pagina: int
    total_elements: int
    registros: int
    registros_descartados: int
    content_hash: str


def reanudacion_almacenada(
    conn: psycopg.Connection,
    *,
    ventana: str,
    fuente: str,
    endpoint: str,
    page_size: int,
) -> bdns.Reanudacion | None:
    """¿Hay un día a medias que se pueda seguir, y por dónde? `None` si no.

    Cinco condiciones, y si falla cualquiera se devuelve `None` -- que
    significa "recórrelo entero", nunca un error:

    0. **Hay al menos dos páginas almacenadas.** Con una sola, la página de
       control *es* la 0: no se ahorraría ninguna petición y costaría una de
       más cuando no encajase.
    1. **Sólo cuenta el `page_size` con el que se va a pedir.** La página 3 a
       200 y la 3 a 10000 son recortes distintos, no versiones.
    2. **El prefijo es contiguo desde la 0.** Es lo que deja un recorrido
       interrumpido, porque `guardar_pagina` confirma en orden; un hueco
       significa que pasó otra cosa, y saltárselo no es la respuesta.
    3. **Todas declaran el mismo `total_elements`.** Una página rezagada sólo
       se cura si alguien se la vuelve a pedir, y reanudar es no volver a
       pedirla: sin esto, `cobertura` vería dos totales para siempre.
    4. **Lo almacenado no llega al total declarado**: la firma de un día
       interrumpido. Una ventana que ya suma su total no está a medias.

    No mira el último cambio de total de la ventana, y no hace falta (diseño B6
    §2.1, la revisión de puerta, N-2): la página de control se vuelve a pedir y
    `guardar_pagina` la re-observa si quedó atrás de ese cambio, y las anteriores
    a ella no pueden ser más viejas, porque un recorrido las escribe en orden.
    Si algo las dejara atrás, `_recorte_vigente` se niega y el barrido siguiente
    recorre el día entero.

    Transacción: del llamante, que esto lee y no cierra nada. No sale a la red.

    Por qué no hace falta esquema nuevo: "qué páginas de esta ventana tengo" es
    una consulta, no una columna, y una columna aparte sería una segunda
    afirmación sobre el mismo hecho. Y no reutiliza `_recorte_vigente` porque
    aquélla lanza en cuanto la suma no cuadra, que es justo lo que pasa aquí."""
    with conn.cursor() as cur:
        columnas = sql.SQL(", ").join(
            sql.Identifier(c) for c in _FilaDePrefijo._fields
        )
        cur.execute(
            sql.SQL(
                "SELECT DISTINCT ON (pagina) {columnas} FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND ventana = %s "
                "AND page_size = %s "
                "ORDER BY pagina, fetched_at DESC, id DESC"
            ).format(t=sql.Identifier(TABLA), columnas=columnas),
            (fuente, endpoint, ventana, page_size),
        )
        filas = [_FilaDePrefijo(*f) for f in cur.fetchall()]

    if len(filas) < 2:
        return None
    if [f.pagina for f in filas] != list(range(len(filas))):
        return None
    if len({f.total_elements for f in filas}) != 1:
        return None

    total = filas[0].total_elements
    recibidos = sum(f.registros + f.registros_descartados for f in filas)
    if recibidos >= total:
        return None

    control = filas[-1]
    return bdns.Reanudacion(
        pagina_control=control.pagina,
        recibidos_antes=recibidos - (control.registros + control.registros_descartados),
        total_elements=total,
        content_hash=control.content_hash,
        descartados=control.registros_descartados,
    )


def tiene_observaciones(
    conn: psycopg.Connection,
    *,
    ventana: str,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> bool:
    """¿Guarda L0 alguna página de esta ventana, cuadre o no?

    Devuelve un booleano y no un número de páginas a propósito: la pregunta es
    de existencia, y cualquier recuento invitaría a usarlo como cobertura, que
    es lo que `cobertura` se niega a dar sin cuadrarlo antes.

    Transacción: del llamante. No sale a la red.

    Por qué: `cobertura` no distingue "nunca se ingirió" de "está ingerido pero
    no cuadra" --las dos salen por la misma excepción-- y para quien decide qué
    hacer con un día son opuestas: que la fuente declare cero registros es un
    hecho comprobado si el día nunca se vio, y una contradicción si no."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT EXISTS (SELECT 1 FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND ventana = %s)"
            ).format(t=sql.Identifier(TABLA)),
            (fuente, endpoint, ventana),
        )
        fila = cur.fetchone()
        assert fila is not None  # SELECT EXISTS devuelve siempre una fila
        (existe,) = fila
    return existe


def ultima_pagina_vista(
    conn: psycopg.Connection,
    *,
    ventana: str,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> datetime | None:
    """El `fetched_at` más nuevo de cualquier página de esta ventana, de
    cualquier `page_size`, cuadre o no el recorte; `None` si L0 no guarda
    ninguna.

    Transacción: del llamante. No sale a la red.

    Por qué no mira el recorte: una decisión de una persona sobre el día se
    compara con lo último que L0 recibió de él, y eso no depende de que el
    recorte cuadre ni de qué `page_size` lo trajo (diseño B6 §2.3)."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT max(fetched_at) FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND ventana = %s"
            ).format(t=sql.Identifier(TABLA)),
            (fuente, endpoint, ventana),
        )
        fila = cur.fetchone()
        assert fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
    return fila[0]


def ventanas_tocadas(conn: psycopg.Connection, *, desde: datetime) -> list[str]:
    """Las ventanas de BDNS con alguna página guardada en L0 desde `desde`
    (incluido), en orden. `desde` lleva zona: uno sin ella se leería en la
    zona de la sesión. Transacción: del llamante. No sale a la red.

    Por qué basta `fetched_at`: `guardar_pagina` sólo escribe cuando cambió el
    contenido, los descartes o el total declarado (o la página quedó atrás de un
    cambio de total de su ventana), así que una ventana sin página nueva no puede
    proyectarse distinto. El error va hacia más días,
    nunca hacia menos (diseño T1 §1.7 y §2.10, DT1-11)."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT DISTINCT ventana FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND fetched_at >= %s"
            ).format(t=sql.Identifier(TABLA)),
            (FUENTE_BDNS, bdns.ENDPOINT_CONCESIONES, desde),
        )
        return sorted(fila[0] for fila in cur.fetchall())


class _FilaVigenteConContenido(NamedTuple):
    """Una fila del recorte vigente, con nombre y no por posición, con
    todas las columnas -- la forma que devuelve `_recorte_vigente` cuando
    se llama con `con_contenido=True` (el caso de `leer_ventana`, que sí
    necesita `contenido`).

    **Esta clase es la única fuente de verdad sobre el orden de columnas del
    recorte vigente.** Todo lo demás sale de aquí mecánicamente:
    `_FilaVigenteSinContenido` se genera quitando `"contenido"` de `_fields`, y
    las dos consultas de `_recorte_vigente` piden exactamente
    `fila_cls._fields` con `sql.Identifier` por columna.

    Por qué: con la lista del `SELECT` escrita a mano, intercambiar
    `registros`/`registros_descartados` en una sola de las dos ramas deja
    `cobertura()` devolviendo el recuento de descartes con la etiqueta
    `registros` puesta, y nada lo nota. Generándola desde `_fields`, esa grieta
    deja de ser expresable."""

    pagina: int
    registros: int
    registros_descartados: int
    total_elements: int
    contenido: str
    fetched_at: datetime
    source_url: str


#: Generada --no escrita-- a partir de `_FilaVigenteConContenido._fields`: lo
#: que devuelve `_recorte_vigente` con `con_contenido=False`. Es un tipo
#: aparte, sin el campo y no con él a `None`, para que leer `.contenido` aquí
#: sea un `AttributeError` inmediato y no un valor que viaja.
if TYPE_CHECKING:
    # Sólo para mypy, que no sabe leer un `NamedTuple(...)` cuyos campos no son
    # una lista literal: la forma que la rama de ejecución genera. En ejecución
    # manda la otra rama; si las dos divergen, mypy se equivoca, no el programa.
    class _FilaVigenteSinContenido(NamedTuple):
        pagina: int
        registros: int
        registros_descartados: int
        total_elements: int
        fetched_at: datetime
        source_url: str

else:
    _FilaVigenteSinContenido = NamedTuple(
        "_FilaVigenteSinContenido",
        [
            (campo, _FilaVigenteConContenido.__annotations__[campo])
            for campo in _FilaVigenteConContenido._fields
            if campo != "contenido"
        ],
    )


class _RecorteVigente(NamedTuple):
    """El recorte vigente de una ventana, ya cuadrado. Ver
    `_recorte_vigente`."""

    #: El `page_size` de la observación más reciente -- el único que
    #: cuenta.
    page_size: int
    #: Una fila por página vigente, en orden de `pagina`. `total_elements` es
    #: el mismo en todas -- ya se comprobó -- y se repite por fila porque sale
    #: de la misma consulta. El tipo de cada fila lo decide `con_contenido`.
    filas: list[_FilaVigenteSinContenido | _FilaVigenteConContenido]
    paginas: int
    registros: int
    descartados: int
    total_elements: int


def _recorte_vigente(
    conn: psycopg.Connection,
    *,
    ventana: str,
    fuente: str,
    endpoint: str,
    con_contenido: bool = False,
) -> _RecorteVigente | None:
    """Qué filas de `l0_paginas` cuentan para una ventana ahora mismo, ya
    cuadradas; `None` si la ventana no tiene ninguna observación.

    Cuatro pasos, ninguno prescindible:

    1. **El recorte vigente**: el `page_size` y el `total_elements` de la
       observación más reciente, y las demás se ignoran. Una ventana puede
       haberse traído con más de un `pageSize` y son particiones distintas de
       lo mismo, no versiones. El total declarado fija además dónde acaba el
       día: una página cuyo primer registro caería en `pagina * page_size >=
       total_elements` queda fuera.
    2. **La última observación de cada página** de ese recorte, con
       `DISTINCT ON`: L0 es append-only y sumarlas todas cuenta de más.
    3. **Cuadrar contra `total_elements`**, no publicar la suma. Si no cuadra,
       `CoberturaIrreconciliable`. El total del recorte es el de la observación
       más nueva por construcción: está en el recorte y es la última fila de su
       propia página, y las páginas del recorte tienen que declarar todas el
       mismo. Antes de nada, esa observación tiene que caber en su propio
       final (`pagina * page_size < total_elements`): una página más allá de
       lo que ella misma declara es una contradicción de la fuente, y se
       rechaza aunque el recorte, ignorándola, cuadrase por coincidencia.
    4. **Ninguna página del recorte es anterior al último cambio de total de
       la ventana** (`_ULTIMO_CAMBIO_DE_TOTAL`, de cualquier `page_size`): un
       recorrido que cambia el total re-observa cada página que alcanza
       (`guardar_pagina`), así que una página más vieja que ese cambio no la
       alcanzó el recorrido que fijó el total vigente, aunque declare el mismo
       total. Es lo que deja un día que encoge, pierde una página, vuelve a
       crecer y se corta tras la página 0: la 1, de antes del encogimiento,
       cuadraría con registros que ya no son los del día (diseño B6 §2.1, la
       revisión de puerta, N-2). Re-paginar lo cura.

    `con_contenido` decide qué `SELECT` se ejecuta y **de qué tipo son las
    filas**: no hay ninguna fila con `contenido=None` circulando. Por defecto no
    se trae la columna, que `cobertura` sólo necesita seis enteros y esta
    función corre una vez por cada día que barre el barrido.

    Transacción: del llamante, también cuando se lanza. No sale a la red.

    Por qué vive en un solo sitio: dos copias de la regla podrían divergir, y la
    que divergiera sería la que devuelve el contenido. Qué hacer con `None` no
    es común a los dos llamantes --"no se ha ingerido" y "no tiene registros"
    son distintas-- así que se deja a cada uno.

    Por qué el recorte acaba donde acaba el día: un día que encoge perdiendo
    una página entera deja su observación vieja declarando el total anterior, y
    sin este corte convivirían dos totales para siempre. La observación no se
    marca ni se borra, L0 es historia: el recorte, simplemente, no la lee
    (diseño B6 §2.1). Un recorrido interrumpido dentro del nuevo rango sigue sin
    cuadrar, que es lo que debe."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT page_size, total_elements, pagina FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND ventana = %s "
                "ORDER BY fetched_at DESC, id DESC LIMIT 1"
            ).format(t=sql.Identifier(TABLA)),
            (fuente, endpoint, ventana),
        )
        fila = cur.fetchone()
        if fila is None:
            return None
        page_size, total_declarado, pagina_nueva = fila
        # La observación más nueva tiene que caber en su propio final. Se mira
        # aquí y no a través del recorte: una página más allá de lo que ella
        # declara se contradice aunque otra más vieja declare el mismo total y
        # la ventana cuadrase por coincidencia (diseño B6 §2.1).
        if pagina_nueva * page_size >= total_declarado:
            raise CoberturaIrreconciliable(
                f"la ventana {ventana!r} a pageSize={page_size}: su "
                f"observación más nueva es la página {pagina_nueva} y declara "
                f"un total de {total_declarado}, así que empieza en el "
                f"registro {pagina_nueva * page_size}, más allá de su propio "
                f"final: la fuente se contradice y no hay una cobertura que "
                f"declarar"
            )
        cur.execute(
            sql.SQL(_ULTIMO_CAMBIO_DE_TOTAL).format(t=sql.Identifier(TABLA)),
            (fuente, endpoint, ventana, total_declarado),
        )
        cambio_fila = cur.fetchone()
        assert cambio_fila is not None  # un agregado sin GROUP BY devuelve siempre una fila
        ultimo_cambio = cambio_fila[0]

        if con_contenido:
            fila_cls: type[_FilaVigenteConContenido] | type[_FilaVigenteSinContenido] = (
                _FilaVigenteConContenido
            )
        else:
            fila_cls = _FilaVigenteSinContenido
        # La única lista de columnas: los campos del tipo elegido, en su orden,
        # con `sql.Identifier` por columna para que unir mal la lista no pueda
        # producir SQL válido con otro orden.
        columnas = sql.SQL(", ").join(sql.Identifier(c) for c in fila_cls._fields)

        cur.execute(
            sql.SQL(
                "SELECT DISTINCT ON (pagina) {columnas} "
                "FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND ventana = %s "
                "AND page_size = %s AND pagina * page_size < %s "
                "ORDER BY pagina, fetched_at DESC, id DESC"
            ).format(t=sql.Identifier(TABLA), columnas=columnas),
            (fuente, endpoint, ventana, page_size, total_declarado),
        )
        filas = [fila_cls(*f) for f in cur.fetchall()]

    if not filas:
        # Protege `min()`: la guarda de arriba garantiza que la observación más
        # nueva está en el recorte, pero sobre una lista vacía `min()` lanzaría
        # `ValueError`, fuera de `ErrorIngesta`, y se llevaría el barrido entero
        # en vez de anotar un día.
        raise CoberturaIrreconciliable(
            f"la ventana {ventana!r} a pageSize={page_size} no tiene "
            f"ninguna fila vigente: no debería ser alcanzable, porque la "
            f"observación más nueva tendría que aparecer también en este "
            f"recorte"
        )

    total_min = min(f.total_elements for f in filas)
    total_max = max(f.total_elements for f in filas)
    if total_min != total_max:
        raise CoberturaIrreconciliable(
            f"las {len(filas)} páginas vigentes de la ventana {ventana!r} a "
            f"pageSize={page_size} declaran totalElements distintos (de "
            f"{total_min} a {total_max}): conviven observaciones de dos "
            f"estados de la fuente, así que no hay una cobertura que "
            f"declarar"
        )

    if ultimo_cambio is not None:
        vieja = next((f for f in filas if f.fetched_at < ultimo_cambio), None)
        if vieja is not None:
            raise CoberturaIrreconciliable(
                f"la página {vieja.pagina} de la ventana {ventana!r} a "
                f"pageSize={page_size} es de {vieja.fetched_at}, anterior al "
                f"último cambio de total de la ventana ({ultimo_cambio}): el "
                f"recorrido que fijó el total vigente de {total_min} no la "
                f"alcanzó, y lo que guarda puede ser de antes. No hay una "
                f"cobertura que declarar: re-paginar el día la vuelve a leer"
            )

    registros = sum(f.registros for f in filas)
    descartados = sum(f.registros_descartados for f in filas)
    recibidos = registros + descartados
    if recibidos != total_max:
        raise CoberturaIrreconciliable(
            f"la ventana {ventana!r} a pageSize={page_size} suma "
            f"{recibidos} registros en sus {len(filas)} páginas vigentes "
            f"({registros} organizaciones + {descartados} personas "
            f"físicas) frente a los {total_max} que declara la fuente: no "
            f"cuadra, así que no se publica ninguna cobertura. Es lo que "
            f"deja un recorrido interrumpido: re-paginar el día lo completa"
        )

    return _RecorteVigente(
        page_size=page_size,
        filas=filas,
        paginas=len(filas),
        registros=registros,
        descartados=descartados,
        total_elements=total_max,
    )


def cobertura(
    conn: psycopg.Connection,
    *,
    ventana: str,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> dict:
    """Cobertura declarable de una ventana, **o una excepción**.

    Devuelve `paginas`, `page_size`, `total_elements`, `registros`
    (organizaciones almacenadas), `descartados` (personas físicas
    excluidas por alcance) y `recibidos` (la suma de los dos, que tiene
    que ser `total_elements`).

    Lanza `CoberturaIrreconciliable` si la ventana no tiene ninguna observación
    o si lo almacenado no cuadra contra lo que la fuente declara. El cálculo es
    `_recorte_vigente`, compartido con `leer_ventana`; esta función sólo lo
    traduce al diccionario que se publica.

    Transacción: del llamante, que esto lee y no cierra nada -- un `rollback`
    aquí descartaría en silencio el trabajo pendiente de quien llama. No sale a
    la red.

    Por qué: responde a la frase que hay que poder publicar --"de los N
    registros de este día, M eran beneficiarios personas físicas excluidos por
    alcance"--, y por eso **no devuelve un número cuando no puede cuadrarlo**.
    Medido sobre el mayor día recorrido entero: 4.596 organizaciones de
    2.199.126 registros, el 0,209%.

    Spec: `docs/superpowers/specs/ingestion/05-scope-rules.md`.
    """
    recorte = _recorte_vigente(conn, ventana=ventana, fuente=fuente, endpoint=endpoint)
    if recorte is None:
        raise CoberturaIrreconciliable(
            f"la ventana {ventana!r} de {fuente}/{endpoint} no tiene "
            f"ninguna observación en L0: no se ha ingerido, que no es "
            f"lo mismo que no tener registros"
        )

    return {
        "paginas": recorte.paginas,
        "page_size": recorte.page_size,
        "total_elements": recorte.total_elements,
        "registros": recorte.registros,
        "descartados": recorte.descartados,
        "recibidos": recorte.registros + recorte.descartados,
    }


class RegistroL0(NamedTuple):
    """Un registro individual, tal y como L0 lo sostiene ahora mismo para
    una ventana -- ver `leer_ventana`.

    `registro` es el dict ya deserializado (`json.loads` sobre el `contenido`
    de su página). Los otros cinco son las coordenadas que permiten volver a
    apuntar a él sin copiarlo: `pagina`, `page_size` y `posicion` lo localizan
    dentro de L0, y `fetched_at` y `source_url` son la procedencia.

    Por qué `page_size`: el grano de `l0_paginas` --y el de la FOREIGN KEY que
    `cuarentena` mantiene contra él-- son seis columnas, así que sin él estas
    coordenadas no identifican una fila."""

    registro: dict
    pagina: int
    page_size: int
    fetched_at: datetime
    posicion: int
    source_url: str


def leer_ventana(
    conn: psycopg.Connection,
    *,
    ventana: str,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> list[RegistroL0]:
    """Los registros que L0 sostiene ahora mismo para una ventana, con sus
    coordenadas de vuelta: lo que el parseo a L1 replaya.

    El recorte -- qué cuenta como vigente -- es el de `cobertura`, compartido
    en `_recorte_vigente`, y **nunca** devuelve una lista que no cuadre contra
    `total_elements`: `CoberturaIrreconciliable` si no cuadra. Distinto de
    `cobertura` en un solo punto y a propósito: una ventana sin ninguna
    observación devuelve `[]` en vez de lanzar, porque aquí la pregunta es
    "¿qué sostiene L0?" y la respuesta honesta de una ventana nunca ingerida es
    "nada". `ContenidoAlterado` si `contenido` no vuelve como texto.

    El orden de salida es el de página y, dentro de cada página, el de
    posición.

    Transacción: del llamante. No sale a la red.

    Por qué vuelve a contar lo construido: lo que se cuadró en
    `_recorte_vigente` es la columna `registros`, no esta lista. Coinciden
    porque `_verificar_ida_y_vuelta` lo impone en escritura, y esta función no
    se fía de esa otra capa."""
    recorte = _recorte_vigente(
        conn, ventana=ventana, fuente=fuente, endpoint=endpoint, con_contenido=True
    )
    if recorte is None:
        return []

    registros: list[RegistroL0] = []
    for fila in recorte.filas:
        assert isinstance(fila, _FilaVigenteConContenido)  # lo pedido con `con_contenido=True`
        if not isinstance(fila.contenido, str):
            raise ContenidoAlterado(
                f"la página {fila.pagina} de {ventana!r} vuelve de la base "
                f"de datos como {type(fila.contenido).__name__} y no como "
                f"texto: la columna 'contenido' no está guardando bytes, "
                f"sino un valor reinterpretado (¿jsonb?), así que no se "
                f"puede confiar en lo que dice contener"
            )
        for posicion, registro in enumerate(json.loads(fila.contenido)):
            registros.append(
                RegistroL0(
                    registro=registro,
                    pagina=fila.pagina,
                    # El mismo `page_size` que decidió cuál es el recorte
                    # vigente: en una ventana pueden convivir observaciones de
                    # varios, así que no basta con "alguno".
                    page_size=recorte.page_size,
                    fetched_at=fila.fetched_at,
                    posicion=posicion,
                    source_url=fila.source_url,
                )
            )

    if len(registros) != recorte.registros:
        raise CoberturaIrreconciliable(
            f"la ventana {ventana!r} declara {recorte.registros} "
            f"registros en su recorte vigente, pero la lista construida a "
            f"partir de 'contenido' trae {len(registros)}: la columna que "
            f"cuenta la cobertura no describe lo que hay realmente "
            f"almacenado (ver `ContenidoAlterado`)"
        )
    return registros


class Declaracion(NamedTuple):
    """Lo que la fuente declaró para una ventana y cuándo se vio por última
    vez: el `total_elements` del recorte, el `fetched_at` más nuevo de sus
    páginas y el total que declaraba la observación anterior. Ver
    `declaracion_vigente`.

    `total_anterior` es el `total_elements` de una sola observación de esta
    misma ventana: la más nueva de las que se hicieron antes que la página más
    vieja del recorte. `None` si no hay ninguna.

    Por qué las tres cifras juntas: la proyección confirma una merma cuando una
    observación completa declara el total del recorte al menos
    `ESPERA_PARA_CONFIRMAR` después de `observada_en`, y su cota parte del recorte
    que leyó la última proyección (`db/mermas.py`). `total_anterior` es el ancla
    de reserva de una ventana que ninguna proyección ha anotado todavía (diseño B6
    §2.2)."""

    total_elements: int
    observada_en: datetime
    total_anterior: int | None


def declaracion_vigente(
    conn: psycopg.Connection,
    *,
    ventana: str,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> Declaracion | None:
    """El total que declara el recorte vigente de una ventana y el instante de
    su página más nueva; `None` si la ventana no tiene ninguna observación.

    Lanza `CoberturaIrreconciliable` si el recorte no cuadra, igual que
    `cobertura` y `leer_ventana`: una ventana que no cuadra no declara nada.
    No trae `contenido`.

    `total_anterior` es el `total_elements` de la observación más nueva de la
    ventana (misma fuente y endpoint, cualquier `page_size`) cuyo `fetched_at`
    es anterior al de la página más vieja del recorte; `None` si no hay
    ninguna. Un recorrido que mueve el total escribe todas las páginas que
    alcanza (`guardar_pagina`, que también re-observa la que vuelve idéntica tras
    un cambio de total) y el recorte se niega si alguna es anterior a ese cambio
    (diseño B6 §2.1, la revisión de puerta, N-2), así que lo anterior a la más
    vieja del recorte es el estado que ese recorrido sustituyó. Tras encoger y
    volver a crecer, `total_anterior` es el del día pequeño, menor que el del
    recorte: no hay merma que confirmar, que es lo cierto para un día que volvió
    a crecer.

    Transacción: del llamante. No sale a la red.

    Por qué el máximo de `fetched_at` y no el de la página 0: el instante que
    importa es cuándo se vio por última vez la ventana entera, y un recorrido
    escribe sus páginas una a una (diseño B6 §2.1). Y por qué `total_anterior`
    vive aquí: es una pregunta sobre L0 y esta capa no conoce el libro de
    conteos; la regla que lo usa es de la proyección (diseño B6 §2.2)."""
    recorte = _recorte_vigente(conn, ventana=ventana, fuente=fuente, endpoint=endpoint)
    if recorte is None:
        return None
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT total_elements FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND ventana = %s "
                "AND fetched_at < %s "
                "ORDER BY fetched_at DESC, id DESC LIMIT 1"
            ).format(t=sql.Identifier(TABLA)),
            (fuente, endpoint, ventana, min(f.fetched_at for f in recorte.filas)),
        )
        anterior = cur.fetchone()
    return Declaracion(
        recorte.total_elements,
        max(f.fetched_at for f in recorte.filas),
        None if anterior is None else anterior[0],
    )


def observaciones_de(
    conn: psycopg.Connection,
    *,
    ventana: str,
    ids: Collection[int],
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> dict[int, datetime] | None:
    """Para cada uno de `ids` que está en el recorte cuadrado de la ventana, el
    `fetched_at` de la página que lo guarda. Un `id` que no está, no aparece.

    `None` si la ventana no tiene observaciones o su recorte no cuadra: L0 no
    puede decir, para ese día, qué copia es más nueva. Lee **una sola ventana**:
    quien compare dos días llama una vez por cada uno. Si un `id` está en dos
    páginas del recorte gana la posterior, que se recorre después. Un registro sin
    `id` entero no aparece: `recorrer_dia` lo deja llegar a L0 para que la
    proyección lo ponga en cuarentena él solo (`_clave_de_concesion`), y no es
    ninguno de los buscados, que son `id` de concesiones de L1 (revisión de la
    PR 15).

    Transacción: del llamante. No sale a la red.

    Por qué `None` y no la excepción ni un diccionario vacío: quien pregunta
    tiene que distinguir "este día no guarda la concesión" de "este día no se
    puede leer". En el segundo caso la proyección no escribe la ventana que
    pregunta (`DiaAjenoIlegible`, diseño B6 §2.4). Y por qué sólo el recorte: una página vieja más allá del final no
    sostiene nada, así que sus `id` no cuentan (diseño B6 §2.1)."""
    try:
        recorte = _recorte_vigente(
            conn,
            ventana=ventana,
            fuente=fuente,
            endpoint=endpoint,
            con_contenido=True,
        )
    except CoberturaIrreconciliable:
        return None
    if recorte is None:
        return None

    buscados = set(ids)
    vistas: dict[int, datetime] = {}
    for fila in recorte.filas:
        assert isinstance(fila, _FilaVigenteConContenido)  # lo pedido con `con_contenido=True`
        for registro in json.loads(fila.contenido):
            id_ = registro.get("id")
            if id_ in buscados:
                vistas[id_] = fila.fetched_at
    return vistas
