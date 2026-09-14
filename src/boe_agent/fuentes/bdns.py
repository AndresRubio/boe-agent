"""Fuente BDNS (infosubvenciones.es): taxonomías y conteo de concesiones.

BDNS descarta en silencio los parámetros de consulta que no reconoce: una
petición con un filtro mal escrito no falla, devuelve HTTP 200 con la tabla
entera sin filtrar. Por eso los nombres de filtro de `contar_concesiones` se
reenvían tal cual el llamante los pase — nunca se inventan aquí — y la
prueba diferencial (`tests/test_filtros_diferenciales.py`) es el único
mecanismo que confirma que un filtro sigue filtrando.

Ver docs/superpowers/specs/ingestion/02-api-bdns.md
"""

from collections.abc import Callable
from datetime import date
from typing import NamedTuple

from boe_agent.canonico import hash_canonico, serializar_canonico
from boe_agent.errores import ErrorIngesta
from boe_agent.http import Cliente, RespuestaInvalida
from boe_agent.mascara import es_mascara_inicial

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
    """Trae un endpoint de taxonomía. A diferencia de `concesiones/busqueda`,
    estos endpoints devuelven un array JSON desnudo, no el sobre paginado
    -- por eso no se pide `exige_advertencia`. Si el cuerpo no es una lista
    (p. ej. si el endpoint empezara a envolver la respuesta), se rompe alto
    en vez de admitir en silencio una forma que ya no entendemos.

    Un array vacío tampoco se admite: ninguna de las ocho taxonomías está
    legítimamente vacía, así que `[]` con status 200 es un modo de fallo
    más de una fuente que ya tiene tres, no la observación de que la
    dimensión se haya quedado sin registros. `db.taxonomias.cargar` lo
    vuelve a rechazar por su cuenta (LoteVacio): ahí el daño sería tumbar
    la dimensión entera, así que la guarda no puede depender solo de que
    los datos hayan llegado por aquí.

    Devuelve `(registros, url_efectiva)`. La URL viaja pegada a los datos
    porque es su procedencia y `url_taxonomia` por sí sola no sirve para
    eso: omite `vpd=GE` a propósito, así que describe una petición
    distinta de la que se acaba de hacer. Quien guarde estos registros
    debe guardar esta URL, no la otra."""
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
    `concesiones/busqueda` (p. ej. `finalidad=12`,
    `fechaDesde="01/01/2025"`). No se inventan ni traducen nombres de
    parámetro: uno mal escrito no da error, da la tabla sin filtrar, que es
    exactamente el fallo que la prueba diferencial existe para detectar.

    `pageSize=1` porque solo se necesita `totalElements` del sobre
    paginado, no el contenido. `page`/`pageSize` van al final del dict para
    que ganen sobre cualquier filtro que (por error) use esos mismos
    nombres -- de lo contrario un `contar_concesiones(c, pageSize=100)`
    pediría en silencio cien filas en vez de una."""
    url = f"{BASE}concesiones/busqueda"
    params = {**filtros, "page": 0, "pageSize": 1}
    return cliente.total_elements(url, params=params)


def contar_dia(cliente: Cliente, dia: date) -> int:
    """Cuenta las concesiones que BDNS declara para el día `dia` entero,
    pedido como ventana cerrada (`fechaDesde == fechaHasta`).

    Existe para que un día generado por aritmética -- lo que hace la unidad
    3, la primera parte del proyecto que fabrica fechas en vez de leerlas
    de un fixture -- no pueda llegar a `contar_concesiones` sin pasar por
    `_fecha_bdns`. Sin esta función, un sondeo de un día tendría dos rutas
    hacia el mismo endpoint: la de `contar_concesiones`, que reenvía
    `fechaDesde`/`fechaHasta` tal cual se le pasen porque no sabe qué es una
    fecha válida, y la de `recorrer_dia`, que sí formatea. Medido en vivo:
    `fechaDesde=fechaHasta=32/13/2025` -- mes 13, día 32, un valor que
    `date` nunca produciría pero que una cuenta manual de "un mes tiene 31
    días" sí puede -- no da error; BDNS hace rodar el desbordamiento hacia
    adelante y responde 200 con 7 registros para 2026-02-01. Ese conteo
    sería real y verosímil, y de un día distinto del pedido. Tomar `date`
    en vez de una cadena hace ese fallo imposible de construir, no solo
    detectable."""
    fecha = _fecha_bdns(dia)
    return contar_concesiones(cliente, fechaDesde=fecha, fechaHasta=fecha)


# --------------------------------------------------- grandesbeneficiarios
#
# **Por qué el bloque entero vive aquí arriba y no junto a `recorrer_dia`,
# que es a quien más se parece.** Por nada de diseño: mientras esto se
# escribía, otra tarea de la unidad 6 estaba reescribiendo `recorrer_dia`
# (persistir `ultima_pagina` para reanudar un mega-día), y las dos ramas
# tocan el mismo fichero. Un bloque nuevo pegado a esa función es un
# conflicto de fusión garantizado sobre código que ninguna de las dos
# tareas ha cambiado. El precio es que `recorrer_grandes_beneficiarios`
# nombra `VentanaVacia`, `PaginacionIncompleta` y `_leer_sobre`, que se
# definen más abajo: en Python eso se resuelve en tiempo de llamada y no
# hay ciclo posible dentro de un módulo. Cuando las dos ramas estén
# integradas, mover este bloque debajo de `_primer_id` es un corte y pega
# sin cambio de comportamiento.


#: El endpoint agregado por (entidad, ejercicio). Se guarda literal en
#: cualquier fila que lo cite, así que la constante y lo almacenado no
#: pueden divergir -- misma regla que `ENDPOINT_CONCESIONES`.
ENDPOINT_GRANDES_BENEFICIARIOS = "grandesbeneficiarios/busqueda"

#: Los cuatro campos que trae un registro del endpoint, y no hay un
#: quinto. Medido el 2026-09-13 sobre las 148.916 filas
#: (`_medido.md` §4): `ayudaETotal`, `beneficiario`, `ejercicio`,
#: `idPersona`. **No hay campo de NIF**: el NIF es el primer token de
#: `beneficiario`, igual que en `concesiones/busqueda`.
CAMPOS_GRANDES_BENEFICIARIOS = ("ayudaETotal", "beneficiario", "ejercicio", "idPersona")


class FiltroDeNifIgnorado(ErrorIngesta):
    """Se pidió `nifCif` y llegó una fila que no lo trae como primer
    token, así que el filtro no se está aplicando.

    Es el gemelo de `FiltroDeFechaIgnorado` para el otro filtro que este
    proyecto usa, y existe por el mismo motivo: si `nifCif` pasara a
    descartarse en silencio, la respuesta sería perfectamente válida en
    forma -- sobre correcto, `advertencia` presente, status 200 -- y se
    guardaría el agregado entero (148.916 filas) bajo la etiqueta de una
    entidad. Ni el sobre ni el status lo delatan; lo único que lo delata
    es que cada fila trae su `beneficiario` y el NIF es su primer token.

    La prueba diferencial de `tests/test_filtros_diferenciales.py` mide
    esto una vez, contra la API real, cuando alguien corre `-m red`. Esta
    guarda lo mide en cada página de cada descarga, que es lo que hace
    confiable una fixtura capturada con `nifCif`."""


def url_grandes_beneficiarios() -> str:
    return f"{BASE}{ENDPOINT_GRANDES_BENEFICIARIOS}"


def contar_grandes_beneficiarios(cliente: Cliente, **filtros) -> int:
    """Cuenta las filas de `grandesbeneficiarios` que cumplen `filtros`,
    reenviados tal cual igual que en `contar_concesiones`.

    Existe sobre todo para la prueba diferencial: es la única función de
    este bloque que puede devolver **0** legítimamente, porque un 0 es
    precisamente la evidencia que la prueba busca (un `nifCif` bogus
    tiene que dar 0, no la tabla entera). `recorrer_grandes_beneficiarios`
    no lo admite -- ver su docstring."""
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

    Este endpoint **no tiene parámetro de día** -- es un agregado anual
    por diseño --, así que la regla 4 (*traer datos es por día*) no le
    aplica y el recorrido completo son 15 páginas de 10.000 medidas en
    ~1 s cada una. Lo que sí le aplica, entero, es el modo de fallo
    rector de esta API: un parámetro que no reconoce lo descarta en
    silencio y devuelve la tabla entera con 200. Medido el 2026-09-13:
    `ejercicio=2025`, `ejercicio=1999` y `ZZZbogus=1` devuelven las mismas
    **148.916** filas que no filtrar nada.

    Las cuatro comprobaciones son las mismas que `recorrer_dia` hace sobre
    un día, por las mismas razones y con las mismas excepciones
    (`VentanaVacia`, `PaginacionIncompleta`); léanse allí. Sólo cambia la
    **huella de página**: aquí es `(idPersona, ejercicio)` del primer
    registro, porque este endpoint no trae `id` y ese par es la clave
    natural -- medida única: 32.934 filas y 32.934 `idPersona` distintos
    para 2025 (`_medido.md` §4.2).

    **Un `totalElements` de 0 se rechaza**, aunque un `nifCif` que no
    exista lo produzca legítimamente. Quien quiera preguntar «¿cuántas
    filas tiene esta entidad?» usa `contar_grandes_beneficiarios`, que sí
    admite el 0 porque ahí el 0 es la respuesta. Aquí el 0 llega al final
    de un recorrido cuyo resultado se va a escribir o a conciliar, y un
    recorrido que devuelve un resumen de ceros con aspecto sano es
    exactamente el estado que `VentanaVacia` existe para impedir.

    No es un generador, por el mismo motivo que `recorrer_dia`: las
    comprobaciones sólo pueden hacerse al terminar, y en un generador un
    `break` del llamante las saltaría en silencio.

    Las páginas se piden secuencialmente, sin concurrencia contra la API,
    y **el ritmo no está aquí**: lo impone `http.Cliente` con un intervalo
    mínimo entre peticiones (`http.PAUSA_POR_DEFECTO`), igual para éste
    que para el barrido del año.

    Hasta la revisión de costuras de la unidad 6 esta función tenía un
    parámetro `pausa` y un `time.sleep`, y eran **el único ritmo de un
    camino feliz en todo `src/`**: 15 peticiones por corrida de
    conciliación, el 0,6 % del tráfico del año. Se ha quitado en vez de
    dejarlo conviviendo con el del cliente. Dos capas durmiendo no habrían
    duplicado la espera de hecho -- el intervalo del cliente se mide entre
    comienzos de petición y habría absorbido ésta --, pero sí habrían
    dejado dos sitios donde buscar el ritmo y uno solo donde cambiarlo de
    verdad. Manda el cliente, que es por donde pasan todas las peticiones
    del proyecto.
    """
    if page_size < 1:
        raise ValueError(f"page_size debe ser >= 1, no {page_size}")

    nif_pedido = filtros.get("nifCif")
    url_base = url_grandes_beneficiarios()
    numero = 0
    total: int | None = None
    recibidos = 0
    #: huella del primer registro de cada página ya vista -> nº de página.
    primeros: dict[tuple, int] = {}

    while True:
        sobre, url = cliente.get_json_con_url(
            url_base,
            params={**filtros, "page": numero, "pageSize": page_size},
            exige_advertencia=True,
        )
        contenido, total_declarado = _leer_sobre(sobre, url)

        # Antes que nada, y por el mismo motivo que en `recorrer_dia`:
        # puesta después del `recibidos >= total` de abajo sería
        # inalcanzable, porque con total 0 esa condición se cumple en la
        # primera vuelta.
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
            huella = _huella_grande_beneficiario(contenido[0], numero, url)
            if huella in primeros:
                raise PaginacionIncompleta(
                    f"la página {numero} empieza por la misma fila "
                    f"{huella} que la página {primeros[huella]}: se está "
                    f"devolviendo la misma página una y otra vez, y la suma "
                    f"de longitudes llegaría igualmente a {total} con el "
                    f"agregado a medias"
                )
            primeros[huella] = numero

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
        "paginas": len(primeros),
        "recibidos": recibidos,
        "total_elements": total,
    }


def _huella_grande_beneficiario(fila: dict, numero: int, url: str) -> tuple:
    """`(idPersona, ejercicio)` de una fila: la clave natural del
    endpoint, y lo único con lo que se puede detectar una página
    repetida cuando no hay `id`."""
    id_persona = fila.get("idPersona")
    ejercicio = fila.get("ejercicio")
    if not isinstance(id_persona, int) or isinstance(id_persona, bool):
        raise RespuestaInvalida(
            f"la primera fila de la página {numero} de {url} no trae un "
            f"'idPersona' entero; sin él no se puede comprobar que las "
            f"páginas no se repitan"
        )
    if not isinstance(ejercicio, int) or isinstance(ejercicio, bool):
        raise RespuestaInvalida(
            f"la primera fila de la página {numero} de {url} no trae un "
            f"'ejercicio' entero; sin él no se puede comprobar que las "
            f"páginas no se repitan"
        )
    return (id_persona, ejercicio)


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

    El cuarto invariante del proyecto -- *un resultado vacío es un estado
    de error, no un dato* -- al grano de ventana. Es el gemelo de lo que
    `traer_taxonomia` ya hace con un `[]` desnudo y de lo que
    `taxonomias.LoteVacio` hace en la capa de almacenamiento.

    Desde aquí, `totalElements: 0` con status 200 es indistinguible de una
    fuente que falló. Esta API tiene cuatro modos de fallo documentados
    que no se anuncian, y el que devuelve la tabla entera sin filtrar
    tiene un gemelo natural que no devuelve nada.

    **Qué pasaba sin esto, que es lo que lo hace grave.** `recibidos >=
    total` se cumple en la primera vuelta con `0 >= 0` y rompe el bucle
    antes de que la guarda de "página vacía faltando registros" pueda
    mirar; la comparación final queda en `0 != 0`. El recorrido devolvía
    un resumen de ceros con aspecto sano, sin escribir nada y sin lanzar.
    Y el daño salía de este módulo: `l0.cobertura` distingue "no ingerida"
    de "sin registros", y con una ventana aceptada-y-vacía respondía "no
    se ha ingerido" sobre una ventana que sí se ingirió y cuyo recorrido
    se declaró completo. La escritura volvía imposible la distinción que
    la lectura existe para hacer.

    **Un día de BDNS con cero concesiones puede existir.** La postura
    asentada del proyecto es que negarse en voz alta es mejor que aceptar
    en silencio un vacío sospechoso: confirmarlo a mano cuesta un minuto,
    y el fallo contrario no se descubre hasta que alguien publica una
    cobertura que nadie midió. Si algún día hay que admitir ventanas
    legítimamente vacías, lo que corresponde es registrarlas como tales de
    forma explícita -- una observación de "vacío confirmado" --, no
    ablandar esta guarda."""


class BeneficiarioAusente(ErrorIngesta):
    """Un registro de concesión no trae un `beneficiario` legible, así que
    no se puede decidir si es una persona física.

    Esta es la única pregunta de la que depende la restricción vinculante
    del proyecto -- no persistir personas físicas en ninguna capa, ni
    siquiera en la cruda (`PROGRESS.md` §6) -- y por eso no admite un valor
    por defecto. Con `registro.get("beneficiario", "")`, un renombrado del
    campo en la API haría que la cadena vacía no empezase por `*`, que
    *ningún* registro pareciese una persona física y que el día entero,
    personas incluidas, se escribiera a disco con un contador de descartes
    de 0. No es una hipótesis remota: BDNS cambia la forma de sus
    respuestas y este proyecto ya ha encontrado cuatro modos de fallo
    suyos que no se anuncian.

    De modo que se falla cerrado: sin el campo no hay decisión, y "no hay
    decisión" no es "no es una persona física"."""


class FiltroDeFechaIgnorado(ErrorIngesta):
    """La respuesta trae registros cuya `fechaConcesion` no es el día
    pedido, o que no la traen.

    El modo de fallo rector de esta API: **un parámetro que no reconoce lo
    descarta en silencio y devuelve la tabla entera con status 200**
    (`AGENTS.md`, `02-api-bdns.md`). Si eso le ocurriera a `fechaDesde` o
    `fechaHasta`, la respuesta sería perfectamente válida en forma --
    sobre correcto, `advertencia` presente, status 200 -- y se guardarían
    millones de registros de todo el histórico bajo la etiqueta `ventana`
    de un único día. Ni el sobre ni el status lo delatan.

    Lo único que lo delata es que cada registro trae su propia
    `fechaConcesion`, así que se comprueba contra el día que se pidió. Es
    la versión en tiempo de ejecución de la regla "nada es un filtro hasta
    que una prueba diferencial demuestre que filtra": la prueba
    diferencial corre en CI sobre un día concreto, esto corre en cada
    página de cada descarga.

    Y no es teórico en el otro sentido tampoco: medido el 2026-09-12,
    `fechaDesde=fechaHasta=09/03/2026` -- el mismo día con el día y el mes
    intercambiados -- devuelve **124.471 registros sin error alguno**. El
    formato equivocado que de verdad importa no falla: contesta otro día.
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
    3. `totalElements` cambia a mitad del recorrido. Entonces la suma deja
       de significar nada: compararía el recorrido de un estado contra el
       tamaño de otro. Medido: este mismo proyecto vio el día 2026-09-03
       pasar de 527 a 600 registros en 24 horas.
    4. Una página empieza por el mismo registro que otra anterior. Es la
       forma que tomaría un `page` descartado en silencio: el servidor
       devolvería tres veces la página 0, la suma daría exactamente
       `totalElements` y la guarda 1 pasaría **mientras dos tercios del día
       faltan**. Ese patrón -- una guarda satisfecha mientras la propiedad
       que protege se incumple -- es el modo de fallo característico de
       este proyecto, así que la comprobación no puede apoyarse solo en la
       suma.
    """


class Reanudacion(NamedTuple):
    """Lo que hace falta saber de un día ya empezado para seguirlo sin
    volver a la página 0 -- y sin que este módulo hable con la base de
    datos.

    Es la costura de capas de la tarea 8 de la unidad 6, y son cinco
    valores desnudos a propósito: dos enteros, un total, un hash y un
    contador. Quien los calcula es `db.l0`, que es el único que sabe qué
    hay almacenado; aquí sólo se comparan. `recorrer_dia` sigue siendo
    dueña de su bucle y de sus comprobaciones, que es lo que su propio
    docstring exige y lo que `_medido.md` (D6-5) avisa que se pierde al
    hacer reanudable un recorrido a la ligera: *"sus guardas de paginación
    completa sólo pueden comprobarse al terminar el recorrido"*.

    **Por qué hay una página de control y no un simple `desde_pagina`.**
    Reanudar es exactamente la operación capaz de fabricar una ventana que
    parece completa y no lo es: la mitad de las páginas de una pasada, la
    mitad de otra, y la suma cuadrando. Dos cosas cambian entre dos
    pasadas separadas por horas, y ninguna de las dos la ve la otra:

    1. **El total declarado se mueve.** Medido: 2025 perdió 3.956
       registros netos en uno o dos días, y `fechaAlta` muestra altas de
       hace 562 días. Sobre los ~41 minutos que tarda 2025-11-03 no es
       hipotético. `total_elements` es lo que declaraban las páginas ya
       almacenadas; si la fuente declara otro, esas páginas y las que
       vengan ahora describen dos estados distintos y no se pueden sumar.
    2. **El contenido se desplaza sin que ninguna cifra se mueva.** Un
       registro retirado y otro dado de alta dejan el total intacto y
       corren una posición todas las páginas siguientes. Ninguna suma lo
       delata -- `cobertura()` cuadraría igual --, así que la única forma
       de verlo es volver a pedir la última página almacenada y comparar
       lo que trae contra lo que se guardó. Eso es `pagina_control`, y es
       **una petición de 220**.

    `content_hash` es el sha256 de la serialización canónica de los
    **supervivientes** -- exactamente lo que `l0_paginas.content_hash`
    almacena --, y `descartados` viaja aparte porque el hash no ve las
    personas físicas: una página cuyas organizaciones no se mueven pero a
    la que llegan personas físicas nuevas tiene el mismo hash y no es la
    misma página. Es la corrección 1 de la unidad 2 en `guardar_pagina`,
    subida aquí: sobre el mega-día las personas físicas son el ~96 % de
    los registros, así que comparar sólo el hash sería apoyarse en una
    igualdad que no mira casi nada.

    `recibidos_antes` es la suma de lo recibido por las páginas 0..
    `pagina_control`-1 (la de control no, que se vuelve a pedir y se
    cuenta en esta pasada). Sin él, la comprobación final del recorrido
    -- la que hace falsificable "el día está completo" -- compararía 20
    páginas contra un total de 220.

    Ninguno de los cinco campos tiene valor por defecto: una reanudación
    a la que le falte el hash, o el total, no es construible. La
    alternativa -- un `desde_pagina` suelto -- es la puerta de atrás que
    esquiva `PaginacionIncompleta`, y no puede existir."""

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

    Las dos preguntas juntas porque las dos condicionan la misma
    decisión, y separadas en el mensaje de ninguna parte: quien decide qué
    hacer con un `False` es el recorrido, que no lanza -- vuelve a
    empezar por la página 0.

    Cada una caza algo que la otra no ve, y por eso están las dos:
    un día que crece por el final deja la página de control intacta (sólo
    se mueve el total), y un día que se reordena conservando su tamaño
    deja el total intacto (sólo se mueve el contenido)."""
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
    pageSize=200 y la página 3 con pageSize=10000 son recortes distintos
    de la fuente, y quien la almacene necesita las dos cosas para no
    confundirlas. Que la lleve la propia página, y no la vuelva a leer el
    llamante de su propia variable, es lo que impide que las dos se
    separen.

    `recibidos` es lo que trajo la respuesta y `len(registros)` lo que
    sobrevive al filtro; los dos hacen falta, porque el criterio de
    paginación completa se mide contra lo *recibido* (que es lo que
    `totalElements` cuenta) y el contenido de L0 es lo *superviviente*.
    Medir la paginación contra los supervivientes daría un día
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

    La conversión vive aquí, en un único sitio, y la API pública de este
    módulo recibe `datetime.date`, porque los dos formatos en juego se
    parecen lo bastante como para confundirse y el error no avisa. Medido
    el 2026-09-12 sobre `concesiones/busqueda`:

    | valor de fechaDesde/fechaHasta | respuesta |
    |---|---|
    | `03/09/2026` (correcto) | 600 registros |
    | `2026-09-03` (ISO) | **HTTP 400** |
    | `09/03/2026` (día y mes intercambiados) | **124.471 registros** |

    El formato ISO falla ruidosamente, que es lo de menos. El que importa
    es el tercero: responde otro día, con status 200 y sobre válido."""
    return dia.strftime("%d/%m/%Y")


def es_persona_fisica(registro: dict) -> bool:
    """¿Es `registro` la concesión a una persona física?

    La regla de BDNS (`05-scope-rules.md`): un `beneficiario` que empieza
    por la máscara (`boe_agent.mascara.MASCARA`) es un nombre que la
    fuente ha decidido no publicar, y lo que la fuente oculta no se
    re-identifica ni se almacena. Verificado sobre 2.622 registros de seis
    días: ninguno enmascarado tenía nombre de organización.

    El prefijo lo decide `boe_agent.mascara.es_mascara_inicial` -- la
    misma función que usan `parseo/concesiones.py` y
    `db/l1.py::_revisar_escribible`, para que los tres sitios donde esto
    importa (RGPD, no menos) discrepen en cero, no "todavía en cero". Ver
    ese módulo para el porqué del `.strip()`: BDNS rellena otros campos con
    espacios (`"ES - ESPAÑA "`, el `instrumento` de la fixture), y un
    `startswith` pelado convertiría a esa persona en organización.

    Sin el campo, o con un valor que no es texto, lanza
    `BeneficiarioAusente` en vez de responder `False`: ver su docstring."""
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

    Devuelve `(supervivientes, descartados)` conservando el orden de
    llegada: la posición dentro de la página forma parte de lo que se
    almacena, y reordenar cambiaría el hash de contenido sin que hubiera
    cambiado nada en la fuente.

    El descarte se cuenta, no se olvida: es la cifra que permite publicar
    "de los N registros del día, M eran personas físicas excluidas por
    alcance" en vez de una cobertura silenciosa."""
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


def _primer_id(contenido: list[dict], numero: int, url: str) -> int:
    primero = contenido[0].get("id")
    if not isinstance(primero, int) or isinstance(primero, bool):
        raise RespuestaInvalida(
            f"el primer registro de la página {numero} de {url} no trae un "
            f"'id' entero; sin él no se puede comprobar que las páginas no "
            f"se repitan"
        )
    return primero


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

    Devuelve el resumen del recorrido: `paginas`, `desde_pagina`,
    `recibidos`, `registros` (supervivientes), `descartados` y
    `total_elements`. Los cuatro del medio son los de **esta pasada** --
    lo que se ha traído ahora --, no la cobertura del día: eso lo
    contesta `l0.cobertura`, y confundirlos es cómo un resumen de aspecto
    sano acaba describiendo otra cosa. `desde_pagina` es la página por la
    que el recorrido acabó empezando, que es 0 salvo que se reanudara de
    verdad.

    **`reanudacion`** (unidad 6, tarea 8). Un día de 220 páginas tarda
    ~41 minutos, y un fallo en la página 200 tiraba las 200 peticiones y
    1,4 GB ya escritos en L0. Con una `Reanudacion` -- que la calcula
    quien sabe qué hay almacenado, no este módulo -- el recorrido empieza
    en la página de control en vez de en la 0. Ver `Reanudacion` para qué
    lleva dentro y por qué.

    **Si la reanudación no encaja, se abandona y se recorre el día entero
    desde la página 0. No se lanza.** Lanzar sería no converger: el
    barrido re-paginaría, `l0` volvería a ofrecer la misma reanudación,
    volvería a lanzar, y el día se quedaría en rojo para siempre -- que
    es justo el modo de fallo que esta tarea existe para cerrar. La
    reanudación es una optimización de 200 peticiones; cuando su
    precondición no se cumple, lo correcto es pagarlas.

    **Lo que la reanudación NO relaja.** Ninguna de las cuatro guardas de
    `PaginacionIncompleta` se apaga. La comparación final se hace contra
    `recibidos_antes + recibidos`, así que sigue midiendo la ventana
    entera y no el trozo traído ahora; y el diccionario de primeros
    registros arranca casi vacío, pero la página de control entra en él,
    de modo que un `page` descartado en silencio -- que devolvería la
    página 0 una y otra vez -- no coincide con la página de control,
    abandona la reanudación y se estrella contra la guarda 4 en la pasada
    completa.

    **No es un generador a propósito.** Las comprobaciones que hacen
    falsificable el criterio "la paginación es completa" solo pueden
    hacerse al terminar el recorrido, y en un generador solo se ejecutan si
    quien consume lo agota: un `break`, un `next()` suelto o un
    `islice` las saltarían sin ruido, dejando el día a medias con aspecto
    de completo. Una guarda que el llamante puede apagar sin darse cuenta
    es el modo de fallo que este proyecto lleva repitiendo. Con el callback
    el bucle es de esta función y las comprobaciones no se pueden esquivar.
    Es además el mismo patrón que `taxonomias.cargar_todas(al_completar=)`,
    y por la misma razón: informar según se avanza, porque el llamante
    confirma por página y lo ya escrito es estado real aunque el recorrido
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
    #: id del primer registro de cada página ya vista -> número de página.
    #: Ver el punto 4 de `PaginacionIncompleta`.
    primeros: dict[int, int] = {}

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

        # Antes que nada: una ventana que se declara vacía se rechaza.
        # El sitio importa. Puesta después del `recibidos >= total` de más
        # abajo sería inalcanzable -- con total 0 esa condición se cumple
        # en la primera vuelta --, y el test que la acompañara pasaría sin
        # ejercitarla nunca.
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
                primeros = {}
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
            primero = _primer_id(contenido, numero, url)
            if primero in primeros:
                raise PaginacionIncompleta(
                    f"la página {numero} de {dia_iso} empieza por el mismo "
                    f"registro (id {primero}) que la página "
                    f"{primeros[primero]}: se está devolviendo la misma "
                    f"página una y otra vez, y la suma de longitudes "
                    f"llegaría igualmente a {total} con el día a medias"
                )
            primeros[primero] = numero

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
        "paginas": len(primeros),
        "desde_pagina": desde_pagina,
        "recibidos": recibidos,
        "registros": registros,
        "descartados": descartados,
        "total_elements": total,
    }
