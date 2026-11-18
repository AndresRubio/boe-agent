"""Fuente BDNS (infosubvenciones.es): taxonomías y conteo de concesiones.

Capa `fuentes/`: conoce la forma de las respuestas de BDNS, no abre sockets
ni reintenta (eso es `red/cliente.py`).

Invariantes:
- BDNS descarta en silencio los parámetros de consulta que no reconoce: una
  petición con un filtro mal escrito no falla, devuelve HTTP 200 con la
  tabla entera sin filtrar. Por eso los nombres de filtro se reenvían tal
  cual el llamante los pase — nunca se inventan aquí.
- Un resultado vacío es un estado de error, no un dato.

Spec: docs/superpowers/specs/ingestion/02-api-bdns.md
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable
from datetime import date
from typing import TYPE_CHECKING, NamedTuple

from boe_agent.dominio.canonico import hash_canonico, serializar_canonico
from boe_agent.dominio.errores import ErrorIngesta, RespuestaInvalida
from boe_agent.dominio.mascara import es_mascara_inicial

if TYPE_CHECKING:
    # Sólo para las anotaciones: importar `red.cliente` carga `httpx`, y este
    # módulo lo importan `db/paginas_redactadas.py` y `comandos/proyeccion.py`,
    # que no salen a la red.
    from boe_agent.red.cliente import Cliente

BASE = "https://www.infosubvenciones.es/bdnstrans/api/"

TAXONOMIAS = (
    "finalidades", "instrumentos", "actividades", "regiones",
    "beneficiarios", "objetivos", "reglamentos", "sectores",
)

#: El endpoint de concesiones. Se guarda literal en cada fila de L0, así
#: que la constante y lo almacenado no pueden divergir.
ENDPOINT_CONCESIONES = "concesiones/busqueda"


def url_taxonomia(nombre: str) -> str:
    """URL del endpoint de taxonomía `nombre`. `nombre` debe estar en
    TAXONOMIAS -- ese tuple es el conjunto completo permitido.

    No incluye `vpd=GE`: seleccionar la vertical es responsabilidad de
    quien haga la petición (así lo hace `traer_taxonomia`, pasándolo como
    `params`). Una llamada directa a esta URL sin ese parámetro perdería
    el filtro de vertical en silencio."""
    if nombre not in TAXONOMIAS:
        raise ValueError(f"taxonomía desconocida: {nombre!r}; válidas: {TAXONOMIAS}")
    return f"{BASE}{nombre}"


def traer_taxonomia(cliente: Cliente, nombre: str) -> tuple[list[dict], str]:
    """Trae un endpoint de taxonomía. Devuelve `(registros, url_efectiva)`.

    A diferencia de `concesiones/busqueda`, estos endpoints devuelven un
    array JSON desnudo, no el sobre paginado -- por eso no se pide
    `exige_advertencia`. Si el cuerpo no es una lista, se rompe alto en vez
    de admitir en silencio una forma que ya no entendemos.

    Un array vacío tampoco se admite: ninguna de las ocho taxonomías está
    legítimamente vacía, así que `[]` con status 200 es un modo de fallo más.
    `db.taxonomias.cargar` lo vuelve a rechazar por su cuenta (`LoteVacio`),
    porque la guarda no puede depender de que los datos hayan llegado por
    aquí.

    La URL viaja pegada a los datos porque es su procedencia; `url_taxonomia`
    no sirve para eso -- omite `vpd=GE` a propósito, así que describe otra
    petición."""
    url = url_taxonomia(nombre)
    datos, url_efectiva = cliente.get_json_con_url(url, params={"vpd": "GE"})
    if not isinstance(datos, list):
        raise RespuestaInvalida(
            f"se esperaba un array de taxonomía en {url}, "
            f"se obtuvo {type(datos).__name__}"
        )
    if not datos:
        raise RespuestaInvalida(
            f"la taxonomía '{nombre}' llegó vacía desde {url}; "
            f"ninguna de las ocho está legítimamente vacía"
        )
    return datos, url_efectiva


def aplanar_regiones(arbol: list[dict]) -> list[dict]:
    """Aplana el árbol de `regiones` (anidado bajo la clave `children`) a
    una lista de {id, descripcion, id_padre, nivel}, en orden de
    profundidad. `arbol` es la lista de raíces tal cual la devuelve el
    endpoint -- BDNS trae varias (España y sus comunidades, pero también
    países fuera de España para proyectos transnacionales), no una sola.

    Un id repetido -- en ramas distintas o por un ciclo -- lanza ValueError
    en vez de recorrer indefinidamente o de perder información en
    silencio."""
    planos: list[dict] = []
    vistos: set = set()

    def visitar(nodo: dict, id_padre: int | None, nivel: int) -> None:
        id_ = nodo["id"]
        if id_ in vistos:
            raise ValueError(f"id repetido o ciclo en el árbol de regiones: {id_}")
        vistos.add(id_)
        planos.append(
            {
                "id": id_,
                "descripcion": nodo["descripcion"],
                "id_padre": id_padre,
                "nivel": nivel,
            }
        )
        for hijo in nodo.get("children", []):
            visitar(hijo, id_, nivel + 1)

    for raiz in arbol:
        visitar(raiz, None, 0)

    return planos


def contar_concesiones(cliente: Cliente, **filtros) -> int:
    """Cuenta las concesiones que cumplen `filtros`, reenviados tal cual a
    `concesiones/busqueda` (p. ej. `finalidad=12`, `fechaDesde="01/01/2025"`).

    Por qué: no se inventan ni traducen nombres de parámetro -- uno mal
    escrito no da error, da la tabla sin filtrar. `page`/`pageSize` van al
    final del dict para ganar sobre un filtro que use esos mismos nombres
    por error."""
    url = f"{BASE}concesiones/busqueda"
    params = {**filtros, "page": 0, "pageSize": 1}
    return cliente.total_elements(url, params=params)


def contar_dia(cliente: Cliente, dia: date) -> int:
    """Cuenta las concesiones que BDNS declara para el día `dia` entero,
    pedido como ventana cerrada (`fechaDesde == fechaHasta`).

    Por qué: toma `date`, no una cadena, para que un día generado por
    aritmética no pueda llegar a `contar_concesiones` sin pasar por
    `_fecha_bdns`. BDNS no valida la fecha: un valor imposible como
    `32/13/2025` no da error, rueda el desbordamiento hacia adelante y
    responde 200 con un conteo real de otro día."""
    fecha = _fecha_bdns(dia)
    return contar_concesiones(cliente, fechaDesde=fecha, fechaHasta=fecha)


# --------------------------------------------------- grandesbeneficiarios
#
# Vive aquí arriba y no junto a `recorrer_dia`, a quien más se parece; nombra
# `VentanaVacia`, `PaginacionIncompleta` y `_leer_sobre`, definidos más abajo
# -- en Python se resuelve en tiempo de llamada.


#: El endpoint agregado por (entidad, ejercicio). Se guarda literal en
#: cualquier fila que lo cite, así que la constante y lo almacenado no
#: pueden divergir -- misma regla que `ENDPOINT_CONCESIONES`.
ENDPOINT_GRANDES_BENEFICIARIOS = "grandesbeneficiarios/busqueda"

# Un registro de ese endpoint trae cuatro campos, y no hay un quinto:
# `ayudaETotal`, `beneficiario`, `ejercicio`, `idPersona`. **No hay campo
# de NIF**: el NIF es el primer token de `beneficiario`, igual que en
# `concesiones/busqueda`.


class FiltroDeNifIgnorado(ErrorIngesta):
    """Se pidió `nifCif` y llegó una fila que no lo trae como primer
    token, así que el filtro no se está aplicando.

    Gemelo de `FiltroDeFechaIgnorado` para el otro filtro que usa el proyecto,
    y por el mismo motivo: si `nifCif` pasara a descartarse en silencio, la
    respuesta sería válida en forma --sobre correcto, `advertencia` presente,
    200-- y se guardaría el agregado entero bajo la etiqueta de una entidad.
    Lo único que lo delata es que cada fila trae su `beneficiario` y el NIF
    es su primer token."""


def url_grandes_beneficiarios() -> str:
    return f"{BASE}{ENDPOINT_GRANDES_BENEFICIARIOS}"


def contar_grandes_beneficiarios(cliente: Cliente, **filtros) -> int:
    """Cuenta las filas de `grandesbeneficiarios` que cumplen `filtros`,
    reenviados tal cual igual que en `contar_concesiones`.

    Es la única función del bloque que puede devolver **0** legítimamente:
    un `nifCif` bogus tiene que dar 0, no la tabla entera.
    `recorrer_grandes_beneficiarios` no lo admite."""
    params = {**filtros, "page": 0, "pageSize": 1}
    return cliente.total_elements(url_grandes_beneficiarios(), params=params)


def recorrer_grandes_beneficiarios(
    cliente: Cliente,
    *,
    page_size: int,
    al_recibir: Callable[[list[dict]], None],
    **filtros,
) -> dict:
    """Recorre `grandesbeneficiarios` entero (o el recorte que impongan
    `filtros`), página a página, llamando `al_recibir(registros)`.

    Devuelve `{"paginas", "recibidos", "total_elements"}`.

    Este endpoint **no tiene parámetro de día** --es un agregado anual por
    diseño--, así que la regla de "traer datos es por día" no le aplica. Lo
    que sí le aplica entero es el modo de fallo rector de esta API: un
    filtro ignorado devuelve la tabla completa sin avisar.

    Las cuatro comprobaciones son las de `recorrer_dia`, por las mismas
    razones y con las mismas excepciones; léanse allí. Sólo cambia la
    **clave del registro**: aquí es la fila entera (`_clave_entera`), porque
    este endpoint no trae `id`. Como en `recorrer_dia`, la guarda 4 mira todas
    las claves recibidas en la pasada, no sólo la del primer registro de cada
    página.

    **Un `totalElements` de 0 se rechaza**, aunque un `nifCif` inexistente lo
    produzca legítimamente: para preguntar «¿cuántas filas tiene esta
    entidad?» está `contar_grandes_beneficiarios`, donde el 0 es la
    respuesta. Aquí el 0 llega al final de un recorrido cuyo resultado se va
    a escribir o a conciliar, y un resumen de ceros con aspecto sano es
    justo lo que `VentanaVacia` impide.

    No es un generador, por el mismo motivo que `recorrer_dia`: las
    comprobaciones sólo pueden hacerse al terminar, y un `break` del
    llamante las saltaría en silencio.

    Las páginas se piden secuencialmente y **el ritmo no está aquí**: lo
    impone `cliente.Cliente` (`PAUSA_POR_DEFECTO`), igual para ésta que para
    el barrido del año -- un ritmo propio aquí dejaría dos sitios donde
    buscarlo y uno solo donde cambiarlo.
    """
    if page_size < 1:
        raise ValueError(f"page_size debe ser >= 1, no {page_size}")

    nif_pedido = filtros.get("nifCif")
    url_base = url_grandes_beneficiarios()
    numero = 0
    total: int | None = None
    recibidos = 0
    paginas = 0
    #: Cada fila recibida en esta pasada, entera (`_clave_entera`). Ver el
    #: punto 4 de `PaginacionIncompleta`.
    vistos: set[str] = set()

    while True:
        sobre, url = cliente.get_json_con_url(
            url_base,
            params={**filtros, "page": numero, "pageSize": page_size},
            exige_advertencia=True,
        )
        contenido, total_declarado = _leer_sobre(sobre, url)

        # Antes que nada: puesta después del `recibidos >= total` de abajo
        # sería inalcanzable, porque con total 0 esa condición se cumple en
        # la primera vuelta.
        if total_declarado == 0:
            raise VentanaVacia(
                f"la fuente declara 0 filas para {url}: un resultado vacío "
                f"es un estado de error, no un dato. Para preguntar por un "
                f"recuento que puede ser 0 legítimamente está "
                f"contar_grandes_beneficiarios"
            )

        if total is None:
            total = total_declarado
        elif total_declarado != total:
            raise PaginacionIncompleta(
                f"grandesbeneficiarios declaraba {total} filas al empezar y "
                f"{total_declarado} en la página {numero}: cambió mientras se "
                f"paginaba, así que la suma recibida no se puede comparar con "
                f"ningún total"
            )

        if contenido:
            _sin_repetidos(
                vistos,
                map(_clave_entera, contenido),
                numero=numero,
                donde=url_base,
                total=total,
            )
            paginas += 1

            if nif_pedido is not None:
                _verificar_nif(contenido, nif_pedido, numero, url)

            recibidos += len(contenido)
            al_recibir(contenido)

        if recibidos >= total:
            break
        if not contenido:
            raise PaginacionIncompleta(
                f"la página {numero} de {url} llegó vacía y aún faltan "
                f"{total - recibidos} de las {total} filas declaradas"
            )
        numero += 1

    if recibidos != total:
        raise PaginacionIncompleta(
            f"de {url_base} se recibieron {recibidos} filas para un "
            f"totalElements de {total}"
        )

    return {
        "paginas": paginas,
        "recibidos": recibidos,
        "total_elements": total,
    }


def _clave_entera(registro: dict) -> str:
    """El registro entero en forma canónica: la clave de un registro que no
    trae otra con la que reconocerlo dos veces.

    Por qué el registro entero: un registro que el desplazamiento repite llega
    igual, byte a byte, en las dos páginas, y dos registros que difieren en
    algo son dos registros. Lo que no se sabe es si una parte de la fila ya los
    distingue: que `(idPersona, ejercicio)` sea único en `grandesbeneficiarios`
    sólo está medido dentro de 2025 (`08-measurements.md`), y un `id` que
    falta no distingue nada. Tomar una parte sin medirla haría fallar cada
    pasada sobre dos filas legítimas (revisión de la PR 15). Dos filas iguales
    byte a byte sí fallan cada pasada, como fallaban con el par; que la fuente
    publique alguna no está medido."""
    return serializar_canonico([registro])


def _sin_repetidos[C: Hashable](
    vistos: set[C], claves: Iterable[C], *, numero: int, donde: str, total: int
) -> None:
    """Añade las `claves` de la página `numero` a `vistos`; si alguna ya
    estaba, `PaginacionIncompleta` antes de que la página llegue a
    `al_recibir`. Es la guarda 4 de esa excepción.

    Mira **cada** clave y no sólo la del primer registro de la página, porque
    el solapamiento que importa no empieza por el primero: un alta con la
    clave más alta delante y una baja más abajo, con el total intacto,
    desplazan una posición todas las páginas siguientes, y la siguiente
    empieza por el último registro de la anterior sin que ningún primer
    registro se repita. Que las longitudes sumen el total no lo delata, y la
    ventana se daría por completa con un registro dos veces y otro sin ver
    (ING-1, `2026-11-13-revision-local.md`).

    Un `set` y no la comparación de fronteras (el primero de cada página
    contra el último de la anterior) a propósito: esa solo vale si la fuente
    ordena estrictamente por clave, un orden que ninguna especificación
    garantiza ni la petición pide. Medido: 2,199,126 enteros, el día más
    grande de 2025 (`hechos-medidos.md`), ocupan unos 137 MB en un `set`.

    Sin la clave en el mensaje: la página está sin filtrar, el registro
    puede ser de una persona física y el mensaje acaba en
    `conteos_dia.error_accion`."""
    for clave in claves:
        if clave in vistos:
            raise PaginacionIncompleta(
                f"la página {numero} de {donde} trae un registro que ya "
                f"había llegado en esta pasada, el mismo registro dos veces: "
                f"o se devuelve la misma página una y otra vez, o el "
                f"conjunto se desplazó mientras se paginaba (un alta y una "
                f"baja con el total intacto). La suma de longitudes "
                f"llegaría igualmente a {total} con lo recorrido a medias"
            )
        vistos.add(clave)


def _verificar_nif(contenido: list[dict], nif: str, numero: int, url: str) -> None:
    """Toda fila recibida tiene que traer `nif` como primer token de su
    `beneficiario`. Ver `FiltroDeNifIgnorado`.

    Se compara el **primer token en crudo**, no `nif.extraer_nif`: lo que
    se está vigilando es que el servidor haya aplicado el filtro que se le
    pidió, y eso se responde comparando lo pedido con lo que llegó. Pasar
    antes por una expresión regular de NIF español metería una segunda
    razón por la que la comprobación puede fallar."""
    esperado = nif.strip().upper()
    for fila in contenido:
        beneficiario = fila.get("beneficiario")
        if not isinstance(beneficiario, str):
            raise FiltroDeNifIgnorado(
                f"la página {numero} de {url} trae una fila sin "
                f"'beneficiario' legible, así que no se puede comprobar que "
                f"el filtro nifCif={esperado} se haya aplicado"
            )
        primer_token = beneficiario.split()[:1]
        if primer_token != [esperado]:
            raise FiltroDeNifIgnorado(
                f"la página {numero} de {url} trae una fila cuyo primer "
                f"token no es {esperado}: el filtro nifCif no se está "
                f"aplicando"
            )


class VentanaVacia(ErrorIngesta):
    """La fuente declara `totalElements: 0` para la ventana pedida.

    Por qué: un resultado vacío es un estado de error, no un dato --
    `totalElements: 0` con status 200 es indistinguible de una fuente que
    falló. Sin esta guarda, `recibidos >= total` se cumple en la primera
    vuelta con `0 >= 0` y el recorrido devuelve un resumen de ceros con
    aspecto sano. Un día con cero concesiones puede existir de verdad; si
    hay que admitirlo, lo correcto es registrarlo explícitamente, no
    ablandar esta guarda."""


class BeneficiarioAusente(ErrorIngesta):
    """Un registro de concesión no trae un `beneficiario` legible, así que
    no se puede decidir si es una persona física.

    Por qué: de esta pregunta depende la restricción de no persistir
    personas físicas de BDNS en ninguna capa, así que no admite valor por
    defecto. Con `registro.get("beneficiario", "")`, un renombrado del
    campo haría que ningún registro pareciera persona física y el día
    entero se escribiera con 0 descartes. Se falla cerrado: "no hay
    decisión" no es "no es una persona física"."""


class FiltroDeFechaIgnorado(ErrorIngesta):
    """La respuesta trae registros cuya `fechaConcesion` no es el día
    pedido, o que no la traen.

    Por qué: si `fechaDesde`/`fechaHasta` se descartara en silencio (el
    modo de fallo rector de esta API), se guardarían millones de registros
    del histórico bajo la etiqueta de un único día. Lo único que lo delata
    es que cada registro trae su `fechaConcesion`, comprobado en cada
    página de cada descarga.
    """


class PaginacionIncompleta(ErrorIngesta):
    """No se puede afirmar que el día se haya recorrido entero.

    Cuatro situaciones distintas con la misma consecuencia -- la cobertura
    que se publicaría no es la que se midió --, y por eso comparten
    excepción:

    1. La suma de los `content` recibidos no llega (o se pasa) del
       `totalElements` que la propia respuesta declara.
    2. Una página llega vacía quedando registros por recibir. No puede ser
       la señal de parada (daría el día por completo con menos registros de
       los que el sobre dice) ni puede dejar el bucle pidiendo páginas
       vacías indefinidamente.
    3. `totalElements` cambia a mitad del recorrido: la suma deja de
       significar nada, porque compararía el recorrido de un estado contra
       el tamaño de otro (un día puede ganar o perder registros entre dos
       peticiones).
    4. Un registro llega dos veces en la misma pasada. Dos formas. Un `page`
       descartado en silencio: el servidor devolvería tres veces la página 0,
       la suma daría exactamente `totalElements` y la guarda 1 pasaría
       **mientras faltan dos tercios del día**. Y un día que se desplaza: un
       alta con el id más alto delante y una baja más abajo, con el total
       intacto, corren una posición las páginas siguientes, y una empieza por
       el último registro de la anterior (ING-1, revisión local del
       2026-11-13). En las dos las longitudes suman el total. Una guarda
       satisfecha mientras la propiedad que protege se incumple es el modo
       de fallo característico de este proyecto.
    """


class Reanudacion(NamedTuple):
    """Lo que hace falta saber de un día ya empezado para seguirlo sin
    volver a la página 0 -- y sin que este módulo hable con la base de
    datos.

    Cinco valores desnudos a propósito. Quien los calcula es
    `db.paginas_redactadas`, el que sabe qué hay almacenado; aquí sólo se
    comparan, y `recorrer_dia` sigue siendo dueña de su bucle y de sus
    comprobaciones -- que es lo que se pierde al hacer reanudable un
    recorrido a la ligera, porque sus guardas de paginación completa sólo
    pueden comprobarse al terminar.

    **Por qué hay una página de control y no un simple `desde_pagina`.**
    Reanudar es justo la operación capaz de fabricar una ventana que parece
    completa y no lo es: la mitad de las páginas de una pasada, la mitad de
    otra, y la suma cuadrando. Dos cosas cambian entre pasadas separadas por
    horas, y ninguna ve a la otra:

    1. **El total declarado se mueve.** Si la fuente declara un total
       distinto del que declaraban las páginas almacenadas, unas y otras
       describen estados distintos y no se pueden sumar.
    2. **El contenido se desplaza sin que ninguna cifra se mueva.** Un
       registro retirado y otro dado de alta dejan el total intacto y corren
       una posición todas las páginas siguientes. Ninguna suma lo delata
       --`cobertura()` cuadraría igual--, así que la única forma de verlo es
       volver a pedir la última página almacenada y comparar. Eso es
       `pagina_control`.

    `content_hash` es el sha256 de la serialización canónica de los
    **supervivientes**, exactamente lo que almacena `l0_paginas.content_hash`.
    `descartados` viaja aparte porque el hash no ve las personas físicas: una
    página cuyas organizaciones no se mueven pero a la que llegan personas
    físicas nuevas tiene el mismo hash y no es la misma página.

    `recibidos_antes` es lo recibido por las páginas 0..`pagina_control`-1 (la
    de control no: se vuelve a pedir y se cuenta en esta pasada). Sin él, la
    comprobación final compararía 20 páginas contra un total de 220.

    Ninguno de los cinco tiene valor por defecto: una reanudación sin hash o
    sin total no es construible. La alternativa --un `desde_pagina` suelto-- es
    la puerta de atrás que esquiva `PaginacionIncompleta`."""

    pagina_control: int
    recibidos_antes: int
    total_elements: int
    content_hash: str
    descartados: int


def _control_coincide(
    reanudacion: Reanudacion, contenido: list[dict], total_declarado: int
) -> bool:
    """¿Sigue la página de control siendo la que se almacenó, y sigue la
    ventana declarando el mismo total?

    Las dos juntas porque condicionan la misma decisión, y sin mensaje porque
    quien decide qué hacer con un `False` es el recorrido, que no lanza: vuelve
    a empezar por la página 0. Cada una caza lo que la otra no ve -- un día que
    crece por el final deja la página de control intacta y sólo mueve el total;
    uno que se reordena conservando su tamaño deja el total intacto y sólo
    mueve el contenido."""
    if total_declarado != reanudacion.total_elements:
        return False
    supervivientes, descartados = filtrar_personas_fisicas(contenido)
    return (
        descartados == reanudacion.descartados
        and hash_canonico(serializar_canonico(supervivientes))
        == reanudacion.content_hash
    )


class PaginaConcesiones(NamedTuple):
    """Una página ya filtrada, lista para escribirse en L0.

    `page_size` viaja con la página porque la identifica: la página 3 con
    pageSize=200 y la página 3 con pageSize=10000 son recortes distintos, y que
    lo lleve la propia página --en vez de releerlo el llamante de su variable--
    es lo que impide que las dos se separen.

    `recibidos` es lo que trajo la respuesta y `len(registros)` lo que sobrevive
    al filtro; hacen falta los dos, porque la paginación completa se mide contra
    lo *recibido* (lo que cuenta `totalElements`) y el contenido de L0 es lo
    *superviviente*. Medirla contra los supervivientes daría un día
    "incompleto" cada vez que el filtro hiciera su trabajo."""

    numero: int
    page_size: int
    registros: list[dict]
    descartados: int
    recibidos: int
    total_elements: int
    url: str


def url_concesiones() -> str:
    return f"{BASE}{ENDPOINT_CONCESIONES}"


def _fecha_bdns(dia: date) -> str:
    """El día en el formato que exige BDNS: dd/mm/yyyy.

    La conversión vive en un único sitio y la API pública recibe
    `datetime.date`, porque los formatos en juego se parecen lo bastante
    para confundirse y el error no avisa: el formato ISO falla con HTTP 400,
    ruidoso y sin daño, pero día y mes intercambiados (`09/03/2026` en vez
    de `03/09/2026`) responde con status 200 y sobre válido -- otro día
    distinto del pedido."""
    return dia.strftime("%d/%m/%Y")


def es_persona_fisica(registro: dict) -> bool:
    """¿Es `registro` la concesión a una persona física?

    La regla de BDNS (`docs/superpowers/specs/ingestion/05-scope-rules.md`):
    un `beneficiario` que empieza por la máscara es un nombre que la fuente
    decidió no publicar, y lo que la fuente oculta no se re-identifica ni se
    almacena.

    El prefijo lo decide `dominio.mascara.es_mascara_inicial`, la misma
    función que usan `parseo/concesiones.py` y
    `db/concesiones_versionadas.py::_revisar_escribible`, para que los tres
    sitios donde esto importa (RGPD, no menos) discrepen en cero y no
    "todavía en cero". Ver ese módulo para el porqué del `.strip()`.

    Sin el campo, o con un valor que no es texto, lanza `BeneficiarioAusente`
    en vez de responder `False`."""
    beneficiario = registro.get("beneficiario")
    if not isinstance(beneficiario, str):
        raise BeneficiarioAusente(
            f"un registro de concesión no trae 'beneficiario' legible "
            f"(es {type(beneficiario).__name__}), así que no se puede "
            f"decidir si es una persona física; no se admite por defecto"
        )
    return es_mascara_inicial(beneficiario)


def filtrar_personas_fisicas(registros: list[dict]) -> tuple[list[dict], int]:
    """Separa las organizaciones de las personas físicas.

    Devuelve `(supervivientes, descartados)` conservando el orden de llegada:
    la posición dentro de la página es parte de lo almacenado, y reordenar
    cambiaría el hash sin que hubiera cambiado nada en la fuente. El descarte
    se cuenta, no se olvida -- es lo que permite publicar "de los N registros
    del día, M eran personas físicas excluidas por alcance"."""
    supervivientes = [r for r in registros if not es_persona_fisica(r)]
    return supervivientes, len(registros) - len(supervivientes)


def _leer_sobre(sobre: object, url: str) -> tuple[list, int]:
    """Extrae `(content, totalElements)` comprobando la forma. El cliente
    HTTP ya garantiza que hay `advertencia`; lo que se mira aquí es que las
    dos claves de las que depende el recorrido existan y sean del tipo que
    se espera, en vez de dejar que un KeyError -- que no es
    `ErrorIngesta` -- se escape al orquestador."""
    if not isinstance(sobre, dict):
        raise RespuestaInvalida(
            f"se esperaba el sobre paginado en {url}, se obtuvo "
            f"{type(sobre).__name__}"
        )
    contenido = sobre.get("content")
    if not isinstance(contenido, list):
        raise RespuestaInvalida(f"falta 'content' o no es un array en {url}")
    total = sobre.get("totalElements")
    if not isinstance(total, int) or isinstance(total, bool):
        raise RespuestaInvalida(f"'totalElements' ausente o no entero en {url}")
    return contenido, total


def _verificar_dia(contenido: list[dict], dia_iso: str, numero: int, url: str) -> None:
    """Todo registro recibido tiene que ser del día que se pidió. Ver
    `FiltroDeFechaIgnorado`."""
    for registro in contenido:
        fecha = registro.get("fechaConcesion")
        if fecha != dia_iso:
            raise FiltroDeFechaIgnorado(
                f"la página {numero} de {url} trae un registro con "
                f"fechaConcesion {fecha!r} cuando se pidió {dia_iso!r}: el "
                f"filtro de fecha no se está aplicando"
            )


def _clave_de_concesion(registro: dict) -> int | str:
    """El `id` del registro si es un entero; si no, el registro entero
    (`_clave_entera`), que una cadena nunca confunde con un `id`.

    Por qué no se rechaza el registro sin `id`: rechazarlo aquí tumbaba el día
    entero, que la cola reintentaba hasta `dead_letter`, por un solo registro
    malo (revisión de la PR 15). Ese registro llega a L0 con los demás y la
    proyección lo pone en cuarentena él solo (`INVARIANTE_TIPO`,
    `parseo/concesiones.py`), que es lo que pasaba antes de ING-1. El `id`
    entero sigue siendo la clave del caso normal porque ocupa poco: el día más
    grande cabe en unos 137 MB (`_sin_repetidos`)."""
    id_ = registro.get("id")
    if isinstance(id_, int) and not isinstance(id_, bool):
        return id_
    return _clave_entera(registro)


def recorrer_dia(
    cliente: Cliente,
    *,
    dia: date,
    page_size: int,
    al_recibir: Callable[[PaginaConcesiones], None],
    reanudacion: "Reanudacion | None" = None,
) -> dict:
    """Recorre `concesiones/busqueda` para `dia` entero, página a página,
    llamando `al_recibir(pagina)` con cada una ya filtrada.

    Devuelve el resumen del recorrido: `paginas`, `desde_pagina`, `recibidos`,
    `registros` (supervivientes), `descartados` y `total_elements`. Los cuatro
    del medio son los de **esta pasada** -- lo que se ha traído ahora --, no la
    cobertura del día: eso lo contesta `paginas_redactadas.cobertura`, y
    confundirlos es cómo un resumen de aspecto sano acaba describiendo otra
    cosa. `desde_pagina` es la página por la que el recorrido acabó empezando,
    que es 0 salvo que se reanudara de verdad.

    **`reanudacion`.** Un día grande tarda decenas de minutos, y un fallo
    tardío tiraba todas las peticiones y lo ya escrito en L0. Con una
    `Reanudacion` --que la calcula quien sabe qué hay almacenado, no este
    módulo-- el recorrido empieza en la página de control en vez de en la 0.

    **Si la reanudación no encaja, se abandona y se recorre el día entero
    desde la página 0. No se lanza.** Lanzar sería no converger: el barrido
    re-paginaría, `paginas_redactadas` volvería a ofrecer la misma
    reanudación, volvería a lanzar, y el día se quedaría en rojo para
    siempre. La reanudación es una optimización; cuando su precondición no
    se cumple, lo correcto es pagar el recorrido completo.

    **Lo que la reanudación NO relaja.** Ninguna de las cuatro guardas de
    `PaginacionIncompleta` se apaga. La comparación final es contra
    `recibidos_antes + recibidos`, así que sigue midiendo la ventana entera y
    no el trozo traído ahora; y aunque el conjunto de claves vistas arranque
    vacío, un `page` descartado en silencio --que devolvería la página 0 una
    y otra vez-- no coincide con la de control, abandona la reanudación y se
    estrella contra la guarda 4 en la pasada completa.

    **Lo que la reanudación no ve.** Las páginas anteriores a la de control
    vienen de otra pasada, y la de control no responde por ellas: si entre las
    dos pasadas entran y salen registros en igual número dentro de esas
    páginas (un alta delante y una baja en la página 1), la de control sigue
    idéntica y el total intacto, la suma cuadra y L0 se queda con el registro
    retirado y sin el nuevo. Ninguna guarda lo ve. Sólo `ingesta_de_un_dia`
    reanuda; el barrido, la cola y la corrida programada no. Es ING-4 en
    `pendientes.md` (revisión de la PR 15).

    **No es un generador a propósito.** Las comprobaciones que hacen
    falsificable "la paginación es completa" sólo pueden hacerse al terminar, y
    en un generador sólo se ejecutan si quien consume lo agota: un `break`, un
    `next()` suelto o un `islice` las saltarían sin ruido, dejando el día a
    medias con aspecto de completo. Con el callback el bucle es de esta función
    y no se pueden esquivar -- mismo patrón que
    `taxonomias.cargar_todas(al_completar=)`, y por la misma razón: informar
    según se avanza, porque lo ya escrito es estado real aunque el recorrido
    acabe lanzando.

    Las páginas se piden secuencialmente, sin concurrencia contra la API.
    """
    if page_size < 1:
        raise ValueError(f"page_size debe ser >= 1, no {page_size}")

    fecha = _fecha_bdns(dia)
    dia_iso = dia.isoformat()
    url_base = url_concesiones()

    #: La página por la que empieza el recorrido. Se guarda aparte de
    #: `numero` porque es lo que se informa al terminar, y `numero` avanza.
    desde_pagina = 0 if reanudacion is None else reanudacion.pagina_control
    #: Lo recibido por las páginas anteriores a la de control, que esta
    #: pasada no va a pedir. Entra en la comparación final: ver el
    #: docstring.
    recibidos_antes = 0 if reanudacion is None else reanudacion.recibidos_antes

    numero = desde_pagina
    total: int | None = None
    recibidos = 0
    registros = 0
    descartados = 0
    paginas = 0
    #: La clave de cada registro recibido en esta pasada (`_clave_de_concesion`).
    #: Ver el punto 4 de `PaginacionIncompleta` y `_sin_repetidos`.
    vistos: set[int | str] = set()

    while True:
        sobre, url = cliente.get_json_con_url(
            url_base,
            params={
                "page": numero,
                "pageSize": page_size,
                "fechaDesde": fecha,
                "fechaHasta": fecha,
            },
            exige_advertencia=True,
        )
        contenido, total_declarado = _leer_sobre(sobre, url)

        # Antes que nada: el sitio importa. Puesta después del
        # `recibidos >= total` de más abajo sería inalcanzable -- con total
        # 0 esa condición se cumple en la primera vuelta.
        if total_declarado == 0:
            raise VentanaVacia(
                f"la fuente declara 0 registros para la ventana {dia_iso} en "
                f"{url}: un resultado vacío es un estado de error, no un "
                f"dato. Si el día está legítimamente vacío, confírmalo "
                f"contra la fuente a mano; no se acepta en silencio"
            )

        # La página de control, y sólo ella: se vuelve a pedir para
        # comprobar que lo almacenado sigue describiendo esta ventana. Si
        # no coincide, la reanudación se abandona aquí -- antes de llamar
        # a `al_recibir`, que es lo que escribe -- y el recorrido vuelve a
        # empezar por la página 0 con todos sus contadores a cero. Ver el
        # docstring: no se lanza, porque lanzar sería no converger.
        if reanudacion is not None and numero == reanudacion.pagina_control:
            if not _control_coincide(reanudacion, contenido, total_declarado):
                reanudacion = None
                desde_pagina = 0
                recibidos_antes = 0
                numero = 0
                total = None
                recibidos = 0
                registros = 0
                descartados = 0
                paginas = 0
                vistos = set()
                continue

        if total is None:
            total = total_declarado
        elif total_declarado != total:
            raise PaginacionIncompleta(
                f"el día {dia_iso} declaraba {total} registros al empezar y "
                f"{total_declarado} en la página {numero}: cambió mientras "
                f"se paginaba, así que la suma recibida no se puede comparar "
                f"con ningún total"
            )

        if contenido:
            _sin_repetidos(
                vistos,
                map(_clave_de_concesion, contenido),
                numero=numero,
                donde=dia_iso,
                total=total,
            )
            paginas += 1

            _verificar_dia(contenido, dia_iso, numero, url)

            supervivientes, descartes_pagina = filtrar_personas_fisicas(contenido)
            recibidos += len(contenido)
            registros += len(supervivientes)
            descartados += descartes_pagina
            al_recibir(
                PaginaConcesiones(
                    numero=numero,
                    page_size=page_size,
                    registros=supervivientes,
                    descartados=descartes_pagina,
                    recibidos=len(contenido),
                    total_elements=total,
                    url=url,
                )
            )

        # Contra la ventana entera, no contra lo traído en esta pasada:
        # con `recibidos` a secas, un recorrido reanudado en la página 200
        # daría el día por completo con 20 páginas de 220.
        if recibidos_antes + recibidos >= total:
            break
        if not contenido:
            raise PaginacionIncompleta(
                f"la página {numero} de {dia_iso} llegó vacía y aún faltan "
                f"{total - recibidos_antes - recibidos} de los {total} "
                f"registros declarados"
            )
        numero += 1

    if recibidos_antes + recibidos != total:
        raise PaginacionIncompleta(
            f"del día {dia_iso} se recibieron {recibidos_antes + recibidos} "
            f"registros ({recibidos} en esta pasada desde la página "
            f"{desde_pagina}) para un totalElements de {total}"
        )

    return {
        "paginas": paginas,
        "desde_pagina": desde_pagina,
        "recibidos": recibidos,
        "registros": registros,
        "descartados": descartados,
        "total_elements": total,
    }
