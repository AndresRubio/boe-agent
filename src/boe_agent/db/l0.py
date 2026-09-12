"""Capa L0 de concesiones: una fila por página HTTP, append-only.

L0 es una capa de **redacción**, no los bytes crudos de la respuesta
(docs/superpowers/specs/ingestion/07-layers.md). El filtro de personas
físicas corre en el borde de ingesta, antes de llegar aquí, así que lo que
se guarda son las organizaciones supervivientes re-serializadas por
nosotros. Ninguna persona física llega a disco en ninguna capa: es la
restricción vinculante del proyecto (`PROGRESS.md` §6).

Dos consecuencias que conviene tener delante:

- El hash de contenido es sobre *nuestra* serialización, no sobre lo que
  mandó el servidor. Por eso `serializar_canonico` tiene que ser
  determinista, y por eso la columna es `text`: ver
  `migraciones/0004_l0_paginas.sql`.
- Repetir el `source_url` de una fila devuelve más registros de los que la
  fila contiene -- 600 frente a 291 para el 2026-09-03. La divergencia es
  deliberada. `06-validation.md` exige que el `source_url` reproduzca la
  *petición*, y la reproduce exactamente; lo que no reproduce es el
  contenido almacenado, porque entre una cosa y otra hay una redacción
  declarada.

Fuera de alcance aquí, y a propósito: la detección de cambios entre días,
el re-paginado ante discrepancia y el libro de conteos (unidad 3), y el
parseo a L1 (unidad 4).
"""

from collections.abc import Callable
import hashlib
import json
import sys
from datetime import date

import psycopg
from psycopg import sql

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.errores import ErrorIngesta
from boe_agent.fuentes import bdns
from boe_agent.http import Cliente

#: Se guarda junto a cada página para saber, en retrospectiva, qué versión
#: de esta lógica -- filtro y serializador incluidos -- produjo esos bytes.
#: Si el serializador cambiase, todas las páginas parecerían corregidas a
#: la vez; esta columna es lo que permitirá distinguir ese caso de una
#: corrección real de la fuente.
PARSER_VERSION = "concesiones_l0/1"

#: El valor de la columna `fuente`. Las dos fuentes del proyecto
#: (subvenciones de BDNS, contratos del BOE) comparten tabla de L0 y no se
#: suman nunca; la columna es lo que las mantiene separadas.
FUENTE_BDNS = "bdns"

#: `pageSize=10000` está honrado y medido, y recorta el peor día de 2.148
#: páginas a 215 (`AGENTS.md`). Los tests bajan a 200 para ejercitar la
#: paginación de verdad con un día pequeño.
PAGE_SIZE_POR_DEFECTO = 10000

#: La tabla se compone con `sql.Identifier`, igual que en `taxonomias.py`:
#: hoy es una constante, pero los tests la sustituyen para reproducir el
#: fallo de la columna `jsonb`, así que interpolarla a mano dejaría de ser
#: una cadena literal sin que nada lo notase.
_TABLA = "l0_paginas"

#: Nombre del contador de `ingerir_dia` para cada estado devuelto por
#: `guardar_pagina`. Explícito para que un estado nuevo no se convierta en
#: un KeyError en mitad de una descarga larga.
#: Las restricciones CHECK de `l0_paginas` que describen una **anomalía
#: de la fuente**: la respuesta trajo más filas de las que se pidieron, o
#: más de las que la propia ventana declara. Son fallos esperados de una
#: API que descarta en silencio los parámetros que no reconoce, así que
#: se traducen a `PaginaIncoherente` y el orquestador puede capturarlas
#: con el mismo `except ErrorIngesta` que todo lo demás.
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

#: Las que solo pueden saltar por un **fallo de este módulo**: un número
#: de página negativo (lo pone un contador que empieza en 0 y sube), un
#: contador negativo, un `page_size` que `recorrer_dia` ya rechaza antes
#: de pedir nada, una página sin registros ni descartes (que
#: `recorrer_dia` no entrega nunca), o un `content_hash` que no es un
#: sha256 (nuestra propia función de hash rota). Suben crudas, fuera de
#: `ErrorIngesta`, y eso es deliberado: la unidad 3 es el orquestador, y
#: su `except ErrorIngesta` significa "la fuente devolvió algo raro:
#: anótalo y sigue". Un hash roto entrando por esa puerta se saltaría la
#: página y el proceso continuaría con la función estropeada. Convertir
#: un bug en un fallo esperado es una guarda que se cumple mientras la
#: propiedad que protege -- que los bugs salgan a la luz -- se incumple;
#: el docstring de `ErrorIngesta` lo dice en esos términos.
_CHECKS_DE_ESTE_CODIGO = frozenset(
    {
        "l0_paginas_pagina_no_negativa",
        # `page_size` lo valida `recorrer_dia` antes de pedir nada.
        "l0_paginas_page_size_positivo",
        "l0_paginas_registros_no_negativos",
        "l0_paginas_descartados_no_negativos",
        "l0_paginas_pagina_no_vacia",
        "l0_paginas_hash_es_sha256_hex",
    }
)

_CONTADOR = {
    "nueva": "nuevas",
    "sin_cambios": "sin_cambios",
    "modificada": "modificadas",
    "recontada": "recontadas",
    "redeclarada": "redeclaradas",
}


class PaginaIncoherente(ErrorIngesta):
    """La fila que se iba a escribir incumple una de las restricciones que
    `l0_paginas` impone sobre sí misma.

    Las restricciones CHECK de `0004`/`0005` protegen invariantes reales
    -- una página no trae más registros de los que caben en su
    `page_size`, ni más de los que declara la ventana, ni cero de ambas
    cosas --, pero al saltar llegaban como `psycopg.errors.CheckViolation`
    cruda. `AGENTS.md` promete una única base de la que derivan todos los
    fallos esperados de ingesta, y "la fuente devolvió más filas de las
    que se le pidieron" es un fallo esperado de esta API, no un error de
    programación: descarta en silencio los parámetros que no reconoce, así
    que un `pageSize` que dejara de reconocerse produce exactamente esta
    situación. El orquestador tiene que poder capturarlo con el mismo
    `except ErrorIngesta` que todo lo demás.

    **No se traduce toda violación de CHECK, solo las de la fuente.** Las
    restricciones de `l0_paginas` no son todas la misma clase de cosa:
    que una página no quepa en su `page_size` describe algo que hizo el
    origen, mientras que un `content_hash` que no es un sha256 describe
    que nuestra propia función de hash está rota. `_CHECKS_DE_LA_FUENTE`
    y `_CHECKS_DE_ESTE_CODIGO` reparten cada una de ellas, y lo segundo
    sube crudo. Un CHECK sin clasificar también sube crudo -- es la
    dirección segura -- y hay un test que compara las dos listas contra
    el catálogo de Postgres, de modo que añadir una restricción sin
    decidir de qué lado cae pone la suite en rojo.

    Una violación de unicidad o de NOT NULL sigue subiendo cruda por el
    mismo motivo: serían dos escrituras del mismo grano, o una columna
    sin valor, y eso es algo que arreglar, no algo de lo que informar."""


class CoberturaIrreconciliable(ErrorIngesta):
    """No se puede declarar la cobertura de una ventana, así que no se
    declara ningún número.

    La propiedad rectora del proyecto es que **toda cifra publicada pueda
    declarar su propia cobertura**. De ahí se sigue que, cuando lo
    almacenado para una ventana no cuadra contra el universo que la propia
    fuente declaró, la respuesta correcta es negarse, no devolver la suma
    de lo que haya.

    Tres situaciones lo provocan:

    1. **La ventana no tiene ninguna observación.** "No la he ingerido" y
       "no tiene registros" son cosas distintas, y un 0 confiado las
       confunde justo cuando se publica una cobertura. Es el cuarto
       invariante del proyecto ("un resultado vacío es un error, no un
       dato") en la capa de lectura.
    2. **Las páginas del recorte vigente declaran `total_elements`
       distintos.** Dentro de un recorrido `recorrer_dia` los iguala, así
       que una discrepancia significa que conviven observaciones de dos
       estados de la fuente.
    3. **La suma de las páginas no llega (o se pasa) al
       `total_elements` declarado.** El caso que motivó todo esto: un día
       que encoge de 600 a 380 registros deja la observación vieja de la
       página 2 en la tabla, y sumar la última observación de cada página
       da 580 para un día de 380.

    Qué se cura re-paginando y qué no, porque de eso depende que el
    barrido de la unidad 3 no entre en bucle:

    - Un día que **crece** vuelve a cuadrar en cuanto se re-pagina: todas
      sus páginas se vuelven a pedir, y `guardar_pagina` compara también
      el total declarado, así que ninguna se queda con el viejo. Hasta la
      unidad 3 no era así, y era el defecto más caro de la capa: las
      páginas sin cambios conservaban el total anterior y el día no
      cuadraba nunca.
    - Un día que **encoge perdiendo una página entera** no se cura. Nadie
      vuelve a pedir esa página, así que su última observación se queda
      declarando el total viejo. No es un fallo de la comparación de
      escritura: es que L0 no borra ni caduca nada, y decidir que una
      observación ha dejado de estar vigente sería otro modelo de datos.
      Encoger sin perder ninguna página sí cuadra.

    En los dos casos lo que corresponde aquí es no publicar la cifra.
    """


class ContenidoAlterado(ErrorIngesta):
    """Lo que Postgres devuelve para `contenido` no son los bytes que se
    hashearon.

    La afirmación central de L0 es que `content_hash` es el sha256 de
    `contenido`. Si deja de serlo, la capa entera pierde su sentido:
    `07-layers.md` promete que un arreglo del parser se reproduce desde L0
    sin red, y unidad 4 replayaría unos bytes cuyo hash no cuadra con el
    registrado, sin manera de saber cuál de los dos miente.

    Cubre también el otro modo de que la fila no se describa a sí misma:
    que `registros` no coincida con el número de elementos de
    `contenido`. Es la columna que suma la cobertura publicada, así que
    una fila que diga 291 conteniendo 290 desplaza un número publicado sin
    romper nada más.

    La forma verosímil de romper el hash es cambiar la columna a `jsonb`. jsonb
    reordena las claves y descarta el espacio insignificante, así que
    devuelve un JSON equivalente pero no los mismos bytes -- y lo hace en
    silencio: las escrituras siguen funcionando, `content_hash` se sigue
    guardando, y la comparación de "sin cambios" sigue dando bien porque
    compara contra el hash almacenado, no contra el texto. Nada falla
    hasta que alguien vuelve a leer L0, que es meses después y en otra
    unidad.

    Por eso se comprueba contra el estado *resultante* y dentro de la
    misma transacción, igual que `taxonomias._verificar_jerarquia`: cuesta
    un SELECT por página -- nada al lado de la petición HTTP que la trajo
    -- y convierte una promesa en algo verificado."""


class PersonaFisicaEnL0(ErrorIngesta):
    """Una página a punto de escribirse contiene una persona física.

    El filtro vive en la fuente (`bdns.filtrar_personas_fisicas`); esta
    guarda comprueba, ya en el borde de persistencia y sobre los bytes
    exactos que iban a escribirse, que el filtro efectivamente corrió. Un
    refactor que desconectara el filtro, un llamante que pasara el
    `content` sin filtrar, o un orden de operaciones invertido acaban aquí
    en vez de en disco.

    Se comprueba el texto ya serializado y no la lista de entrada a
    propósito. La propiedad que se protege es "esto no llega a disco", de
    modo que lo que hay que mirar es exactamente lo que iría a disco: una
    guarda que valida una cosa mientras se escribe otra es la forma
    precisa del fallo que este proyecto lleva repitiendo.

    Lo que esta guarda **no** cubre, dicho para que nadie le atribuya de
    más: comparte predicado con el filtro (`bdns.es_persona_fisica`), así
    que no detectaría que la *definición* de persona física sea errónea.
    Esa definición la sujetan sus propios tests. Lo que sí detecta es que
    el filtro no se haya aplicado, que es el fallo verosímil.
    """


def serializar_canonico(registros: list[dict]) -> str:
    """Serialización canónica de los registros de una página.

    Determinista: mismas claves y mismos valores producen los mismos bytes
    sin importar en qué orden llegaron las claves ni en qué proceso se
    ejecute. Es lo que hace utilizable el hash de contenido -- si no lo
    fuera, cada re-ejecución parecería una corrección, L0 crecería sin
    límite y el almacén fabricaría eventos de cambio que nunca ocurrieron,
    justo lo que existe para descartar.

    - `sort_keys=True`: el orden de las claves de la fuente no es parte del
      dato.
    - El orden de los **registros** sí se conserva: la posición dentro de
      la página es parte de lo que se observó, y ordenarlos haría que dos
      páginas distintas pudieran hashear igual.
    - `ensure_ascii=False` + UTF-8: lo almacenado se parece a lo que
      devolvió la fuente, y los bytes hasheados son los guardados.
    - `separators` sin espacios: el espacio incidental no es dato.

    No reutiliza `taxonomias.hash_contenido`, que hace lo mismo con un
    dict, porque allí el texto canónico es intermedio y se tira, mientras
    que aquí es lo que se almacena: hacen falta el texto y el hash por
    separado, y calcularlos dos veces por caminos distintos sería
    justamente la divergencia que hay que evitar."""
    return json.dumps(
        registros, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )


def hash_canonico(canonico: str) -> str:
    """sha256 (hex) de la serialización canónica, sobre sus bytes UTF-8."""
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def _verificar_sin_personas_fisicas(canonico: str, ventana: str, pagina: int) -> None:
    """Relee el texto que está a punto de escribirse y comprueba que no
    queda ninguna persona física. Ver `PersonaFisicaEnL0`.

    Relee en vez de mirar la lista recibida porque lo que se escribe es el
    texto: si la serialización y la lista llegaran a diferir, lo que
    importa es el texto."""
    for registro in json.loads(canonico):
        # es_persona_fisica lanza BeneficiarioAusente si el campo no está
        # o no es texto; también aquí se falla cerrado.
        if bdns.es_persona_fisica(registro):
            raise PersonaFisicaEnL0(
                f"la página {pagina} de la ventana {ventana} lleva al menos "
                f"un beneficiario enmascarado ({registro.get('beneficiario')!r}) "
                f"a punto de escribirse en L0: el filtro de alcance no se ha "
                f"aplicado; no se escribe nada"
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
    byte a byte como se escribió. Ver `ContenidoAlterado`.

    Se compara el texto y además se recalcula el hash sobre lo leído: lo
    que hay que sostener no es "el texto se parece", sino "sha256 de lo
    almacenado == content_hash almacenado", que es la afirmación de la
    que depende todo lo que lea L0 después."""
    cur.execute(
        sql.SQL(
            "SELECT contenido, content_hash, registros FROM {t} WHERE id = %s"
        ).format(t=sql.Identifier(_TABLA)),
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
    # `registros` es la cifra que suma la cobertura publicada, y hasta
    # aquí nadie la contrastaba contra el contenido que dice describir:
    # una fila podía afirmar 291 conteniendo 290 y nada lo notaba. Se
    # cuenta sobre lo leído de la base, no sobre la lista de entrada, por
    # el mismo motivo que el resto de esta función.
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
      número de descartes **y** en el total declarado de la ventana. **No
      se emite ninguna escritura**, ni siquiera para tocar `fetched_at`.
    - `"modificada"`: el contenido cambió; se añade una observación nueva y
      la anterior se conserva intacta.
    - `"recontada"`: el contenido es idéntico pero el número de personas
      físicas descartadas no. También añade una observación.
    - `"redeclarada"`: el contenido y los descartes son idénticos, y lo
      único que ha cambiado es el `total_elements` que la fuente declara
      para la **ventana entera**. También añade una observación.

    **Por qué la comparación mira las tres cosas.** `content_hash` cubre el
    texto de los supervivientes y nada más -- tiene que seguir siendo el
    sha256 de `contenido`, que es lo que `_verificar_ida_y_vuelta` afirma,
    lo que la restricción `l0_paginas_hash_es_sha256_hex` constriñe y de lo
    que depende el replay de la unidad 4. Así que lo que se ha ido
    ampliando dos veces no es el hash, es la **comparación**:

    1. `registros_descartados` (unidad 2, corrección 1). Una página cuyas
       organizaciones no se mueven pero a la que le llegan personas
       físicas nuevas se registraba como `sin_cambios` y la cifra de
       cobertura se quedaba vieja en disco. No es una cifra interna:
       `05-scope-rules.md` pide el descarte por día justamente para que un
       titular pueda declarar su propia cobertura, así que la frase
       publicada sería falsa mientras todas las guardas informan de salud.
       Medido: entre las dos observaciones del 2026-09-03 llegaron 73
       registros, 57 de ellos personas físicas.
    2. `total_elements` (unidad 3). El mismo defecto un grano más arriba, y
       peor: el total no describe esta página sino la ventana, así que una
       página que no se mueve lo deja envejecer aunque el día sí se haya
       movido. En un día de **una sola página** eso no se nota -- el total
       viaja en la misma fila que el contenido --, que es por lo que los
       tests de la unidad 2 nunca lo vieron. En un día de varias, las
       páginas que no cambian conservan el total viejo, la que cambia trae
       el nuevo, y `cobertura` exige que las páginas vigentes coincidan:
       el día **no vuelve a cuadrar nunca**, por muchas veces que se
       re-pagine (medido: tres re-paginados seguidos sin mover nada). Y
       crecer es el comportamiento medido de esta fuente -- +13,9 % en 24
       horas, un día de hace catorce meses ganando un registro --, no una
       hipótesis: a `pageSize=10000` esto afectaba justo a los días que
       llevan más dinero (2025-07-15, 3 páginas; 2026-03-12, 13;
       2025-12-01, 215).

    Lo que cuesta la corrección, dicho en voz alta: re-paginar un día que
    ha crecido escribe ahora una observación de **cada** página, contenido
    incluido, y no solo de las que cambiaron -- 215 filas en el peor día.
    Se acepta porque la alternativa no era escribir menos, sino no
    converger: antes, ese mismo día se re-paginaba en cada barrido y
    escribía en cada uno; ahora escribe una vez y luego es `sin_cambios`.

    Se distinguen `recontada` y `redeclarada` de `modificada` y entre sí en
    vez de agruparlas porque son tres hechos distintos: "la fuente corrigió
    los datos de esta página", "los mismos supervivientes con otra cuenta
    de descartes" y "en esta página no cambió nada, solo el total que
    declara el día". Un operador que leyera `{'modificadas': 3}` concluiría
    que hubo tres correcciones de concesiones donde no hubo ninguna, que es
    la clase de dict de contadores de aspecto saludable sobre otra realidad
    que este proyecto lleva corrigiendo; y apilar el tercer significado
    sobre `recontada` escondería cuál de las dos cifras se movió, que es
    justo lo que hay que poder distinguir.

    Cuando cambia más de una cosa manda la afirmación más fuerte --
    contenido, luego descartes, luego total declarado --, por el mismo
    motivo: decir `redeclarada` de una página cuyo contenido también cambió
    escondería la corrección detrás del total de la ventana.

    L0 no tiene `valid_to` ni estado vigente marcado: es inmutable y
    append-only, y "la versión actual de esta página" es su fila de
    `fetched_at` más alto. Una corrección de la fuente añade una fila; no
    sustituye ninguna. BDNS solo enseña el presente, así que esas filas son
    el único sitio donde quedará constancia de que el dato cambió.

    El camino "sin cambios" emite cero escrituras a propósito: `fetched_at`
    forma parte del grano, de modo que un INSERT de más no chocaría contra
    ninguna restricción -- pasaría inadvertido y triplicaría el almacén en
    cada re-backfill, además de mover la fecha de observación de un dato
    que no se ha vuelto a observar cambiar. Es el mismo invariante que
    `taxonomias.cargar` ya sostiene para las dimensiones.

    La transacción es de esta función: una página, un commit (decisión 3 de
    la unidad 2). Un fallo a mitad de día deja un día parcial que la
    siguiente ejecución completa, en vez de mantener una transacción
    abierta a lo largo de 215 peticiones en un día grande.

    Precondición: `conn.autocommit` debe ser False, igual que en
    `migraciones.aplicar` y `taxonomias.cargar` y por el mismo motivo.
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
            # La última observación de *esta* página. El desempate por
            # `id` descendente es necesario: `now()` es el instante de
            # inicio de la transacción, así que dos observaciones podrían
            # (en teoría) compartir `fetched_at` y "la última" quedaría sin
            # definir.
            cur.execute(
                sql.SQL(
                    "SELECT content_hash, registros_descartados, "
                    "total_elements FROM {t} "
                    "WHERE fuente = %s AND endpoint = %s AND ventana = %s "
                    "AND page_size = %s AND pagina = %s "
                    "ORDER BY fetched_at DESC, id DESC LIMIT 1"
                ).format(t=sql.Identifier(_TABLA)),
                (fuente, endpoint, ventana, page_size, pagina),
            )
            anterior = cur.fetchone()

            if anterior is not None:
                hash_anterior, descartados_anterior, total_anterior = anterior
                # Las tres columnas que deciden si hay algo que escribir.
                # Dejar fuera cualquiera de ellas es dejar envejecer en
                # disco una cifra que alguien publica: ver el docstring.
                if (
                    hash_anterior == hash_
                    and descartados_anterior == descartados
                    and total_anterior == total_elements
                ):
                    # Cero escrituras. El rollback cierra la transacción de
                    # solo lectura que abrió el SELECT: sin él, un llamante
                    # que no cierre la conexión la deja
                    # idle-in-transaction, que es la misma lección que dejó
                    # `migraciones.aplicar`.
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
                ).format(t=sql.Identifier(_TABLA)),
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
            (id_fila,) = cur.fetchone()
            _verificar_ida_y_vuelta(
                cur, id_fila, canonico, hash_, len(registros), ventana, pagina
            )
    except psycopg.errors.CheckViolation as exc:
        conn.rollback()
        # Solo las anomalías de la fuente entran en la jerarquía de
        # errores esperados. Lo demás -- incluido un CHECK que nadie haya
        # clasificado todavía -- sube crudo: ante la duda, que se vea.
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
    # De la afirmación más fuerte a la más débil: cuando se mueve más de
    # una cosa manda la primera. Decir "recontada" de una página cuyo
    # contenido también cambió escondería la corrección detrás del
    # recuento, y decir "redeclarada" de cualquiera de las dos escondería
    # lo que de verdad pasó en esta página detrás del total del día.
    if hash_anterior != hash_:
        return "modificada"
    if descartados_anterior != descartados:
        return "recontada"
    return "redeclarada"


def ingerir_dia(
    conn: psycopg.Connection,
    cliente: Cliente,
    dia: date,
    *,
    page_size: int = PAGE_SIZE_POR_DEFECTO,
    al_completar: Callable[[int, str], None] | None = None,
) -> dict:
    """Trae `dia` entero de `concesiones/busqueda` y lo deja en L0.

    Recorre todas las páginas, aplica el filtro de alcance en el borde y
    guarda los supervivientes de cada página en su propia transacción.

    Devuelve el resumen del recorrido (`paginas`, `recibidos`, `registros`,
    `descartados`, `total_elements`) más el reparto por estado (`nuevas`,
    `sin_cambios`, `modificadas`, `recontadas`, `redeclaradas`), uno por
    cada estado que `guardar_pagina` puede devolver.

    Ojo al leer `registros` y `descartados`: son los de **este** recorrido,
    no la cobertura almacenada del día. Si el recorrido falla a mitad, o si
    otras páginas vienen de ejecuciones anteriores, la cobertura vigente es
    la que devuelve `cobertura()`.

    Lanza -- sin deshacer las páginas ya confirmadas, que son observaciones
    válidas -- `VentanaVacia` si la fuente declara cero registros para el
    día (un vacío sospechoso es un error, no un dato, también al grano de
    ventana), `PaginacionIncompleta` si no se puede afirmar que el día se
    recorrió entero, `FiltroDeFechaIgnorado` si llegan registros de otro
    día, `PersonaFisicaEnL0` si algo sin filtrar llega al borde de
    escritura, `PaginaIncoherente` si la fuente trae más registros de los
    que se le pidieron, y lo que lance el cliente HTTP (`BloqueoWAF`,
    `RespuestaInvalida`) ante una respuesta que no es dato.

    Si se pasa, `al_completar(pagina, estado)` se llama según cada página
    se confirma, no al final. `guardar_pagina` confirma por página, así que
    lo escrito antes de un fallo es estado real y duradero, y un informe
    que solo se emita al final se lo lleva por delante la excepción: es la
    misma lección que dejó `cargar_todas`, donde el operador no llegaba a
    enterarse de qué tablas sí se habían cargado. En un día grande (215
    páginas) es además la única señal de avance.

    La `ventana` que se almacena es el día en ISO (`2026-09-03`), no el
    `dd/mm/yyyy` que pide la API: ordena bien y no depende del formato de
    la fuente. La conversión al formato de BDNS la hace `recorrer_dia` en
    un único sitio, porque `09/03/2026` -- el mismo día con día y mes
    intercambiados -- devuelve otro día sin error.
    """
    ventana = dia.isoformat()
    # Los contadores se arrancan desde `_CONTADOR` y no con un dict escrito
    # al lado: con dos listas, un estado nuevo suma sobre una clave que
    # nadie lee y el resumen informa de menos páginas de las que se
    # tocaron sin que nada falle. Es la misma razón por la que `_CONTADOR`
    # existe -- que un estado sin contador reviente en vez de perderse.
    contadores = dict.fromkeys(_CONTADOR.values(), 0)

    def al_recibir(pagina: bdns.PaginaConcesiones) -> None:
        estado = guardar_pagina(
            conn,
            fuente=FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=ventana,
            page_size=pagina.page_size,
            pagina=pagina.numero,
            total_elements=pagina.total_elements,
            registros=pagina.registros,
            descartados=pagina.descartados,
            source_url=pagina.url,
        )
        contadores[_CONTADOR[estado]] += 1
        if al_completar is not None:
            al_completar(pagina.numero, estado)

    resumen = bdns.recorrer_dia(
        cliente, dia=dia, page_size=page_size, al_recibir=al_recibir
    )
    return {**resumen, **contadores}


def tiene_observaciones(
    conn: psycopg.Connection,
    *,
    ventana: str,
    fuente: str = FUENTE_BDNS,
    endpoint: str = bdns.ENDPOINT_CONCESIONES,
) -> bool:
    """¿Guarda L0 alguna página de esta ventana, cuadre o no?

    Es la pregunta que `cobertura` **no** contesta y a propósito: allí,
    "nunca se ingirió" y "está ingerido pero no cuadra" son la misma
    respuesta -- no hay cifra que publicar -- y las dos salen por la misma
    excepción. Para quien decide qué hacer con un día, en cambio, son
    cosas opuestas:

    - Anotar `ingerida` sobre un día que ya estaba, o `repaginada` sobre
      uno que se veía por primera vez, deja un historial que cuenta algo
      que no pasó.
    - Y sobre todo: que la fuente declare cero registros es un hecho
      comprobado si el día nunca se vio, y una **contradicción** si L0 ya
      sostiene registros suyos. Sin poder distinguirlo, la segunda se
      informa como la primera (el crítico C1 de la revisión de la unidad
      3).

    Devuelve un booleano y no un número de páginas a propósito: la
    pregunta es de existencia, y cualquier recuento invitaría a usarlo
    como cobertura, que es justo lo que `cobertura` se niega a dar sin
    cuadrarlo antes.

    La transacción es del llamante, igual que en `cobertura`: esto lee y
    no cierra nada."""
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT EXISTS (SELECT 1 FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND ventana = %s)"
            ).format(t=sql.Identifier(_TABLA)),
            (fuente, endpoint, ventana),
        )
        (existe,) = cur.fetchone()
    return existe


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

    Responde a la frase que `05-scope-rules.md` exige poder publicar: *"de
    los 2.147.632 registros del 2025-12-01, 2.013.406 eran beneficiarios
    personas físicas excluidos por alcance"*. Y por eso **no devuelve un
    número cuando no puede cuadrarlo**: ver `CoberturaIrreconciliable`.

    Cómo se calcula, y por qué cada paso:

    1. **El recorte vigente.** Una ventana puede haberse traído con más de
       un `pageSize`, y son particiones distintas de lo mismo, no
       versiones. Se toma el `page_size` de la observación más reciente y
       se ignoran las demás. Sumarlas mezcla particiones: medido, 477
       organizaciones y 523 personas físicas para un día de 291 y 309.
    2. **La última observación de cada página** de ese recorte, con
       `DISTINCT ON`. L0 es append-only: una página puede tener varias
       observaciones y sumarlas todas cuenta de más.
    3. **Cuadrar contra `total_elements`**, no publicar la suma. Los dos
       primeros pasos, por sí solos, devolvían con aplomo 281/299/580 para
       un día que había encogido a 380: la observación vieja de una página
       que ya no existe seguía contando. Ningún paso de agregación puede
       detectar eso; solo comparar contra el universo que la fuente
       declaró.

    **La transacción es del llamante.** Esta función lee y no cierra nada:
    una versión anterior hacía `conn.rollback()` al terminar, lo que
    habría descartado en silencio el trabajo pendiente de quien la
    llamara. Quien abra la conexión decide cuándo termina la transacción,
    también cuando esto lanza.
    """
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "SELECT page_size FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND ventana = %s "
                "ORDER BY fetched_at DESC, id DESC LIMIT 1"
            ).format(t=sql.Identifier(_TABLA)),
            (fuente, endpoint, ventana),
        )
        fila = cur.fetchone()
        if fila is None:
            raise CoberturaIrreconciliable(
                f"la ventana {ventana!r} de {fuente}/{endpoint} no tiene "
                f"ninguna observación en L0: no se ha ingerido, que no es "
                f"lo mismo que no tener registros"
            )
        (page_size,) = fila

        cur.execute(
            sql.SQL(
                "SELECT count(*), "
                "coalesce(sum(registros), 0), "
                "coalesce(sum(registros_descartados), 0), "
                "count(DISTINCT total_elements), min(total_elements), "
                "max(total_elements) "
                "FROM ("
                "SELECT DISTINCT ON (pagina) "
                "registros, registros_descartados, total_elements "
                "FROM {t} "
                "WHERE fuente = %s AND endpoint = %s AND ventana = %s "
                "AND page_size = %s "
                "ORDER BY pagina, fetched_at DESC, id DESC"
                ") AS ultima_por_pagina"
            ).format(t=sql.Identifier(_TABLA)),
            (fuente, endpoint, ventana, page_size),
        )
        (
            paginas,
            registros,
            descartados,
            totales_distintos,
            total_min,
            total_max,
        ) = cur.fetchone()

    if totales_distintos > 1:
        raise CoberturaIrreconciliable(
            f"las {paginas} páginas vigentes de la ventana {ventana!r} a "
            f"pageSize={page_size} declaran totalElements distintos (de "
            f"{total_min} a {total_max}): conviven observaciones de dos "
            f"estados de la fuente, así que no hay una cobertura que "
            f"declarar"
        )

    recibidos = registros + descartados
    if recibidos != total_max:
        raise CoberturaIrreconciliable(
            f"la ventana {ventana!r} a pageSize={page_size} suma "
            f"{recibidos} registros en sus {paginas} páginas vigentes "
            f"({registros} organizaciones + {descartados} personas "
            f"físicas) frente a los {total_max} que declara la fuente: no "
            f"cuadra, así que no se publica ninguna cobertura. Un día que "
            f"encoge deja observaciones de páginas que ya no existen; "
            f"re-paginarlo es de la unidad 3"
        )

    return {
        "paginas": paginas,
        "page_size": page_size,
        "total_elements": total_max,
        "registros": registros,
        "descartados": descartados,
        "recibidos": recibidos,
    }


def _main() -> None:
    """Punto de entrada: aplica las migraciones pendientes e ingiere un día
    en L0, contra la base configurada en BOE_AGENT_DSN.

    Un script, no un CLI: sin argparse, sin opciones. El día se pasa en ISO
    como único argumento (`python -m boe_agent.db.l0 2026-09-03`) porque
    esta unidad ingiere un día, y el barrido de varios es la unidad 3.
    """
    if len(sys.argv) != 2:
        raise SystemExit("uso: python -m boe_agent.db.l0 AAAA-MM-DD")
    dia = date.fromisoformat(sys.argv[1])

    conn = conectar()
    try:
        aplicar(conn, DIRECTORIO_POR_DEFECTO)
        with Cliente() as cliente:
            # Se informa de cada página según se confirma: si la descarga
            # se rompe a mitad, lo ya escrito es estado real y el operador
            # tiene que poder verlo sin ir a consultar la base.
            resumen = ingerir_dia(
                conn,
                cliente,
                dia,
                al_completar=lambda pagina, estado: print(
                    f"página {pagina}: {estado}"
                ),
            )
            print(resumen)
    finally:
        conn.close()


if __name__ == "__main__":
    _main()
