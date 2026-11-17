"""Fuente BDNS (infosubvenciones.es): taxonomías y conteo de concesiones.

Conoce la forma de las respuestas de BDNS; no abre sockets ni reintenta
(eso es `red/cliente.py`).

Invariantes:
- BDNS descarta en silencio los parámetros que no reconoce: un filtro mal
  escrito devuelve HTTP 200 con la tabla entera sin filtrar. Por eso los
  nombres de filtro se reenvían tal cual los pase quien llama, nunca se
  inventan aquí.
- Un resultado vacío es un estado de error, no un dato.

Spec: docs/superpowers/specs/ingestion/02-api-bdns.md; su sección «The
source module `fuentes/bdns.py`» tiene los casos de los recorridos y sus
razones. Capas (07-layers): `docs/superpowers/specs/ingestion/07-layers.md`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import TYPE_CHECKING, NamedTuple

from boe_agent.dominio.canonico import hash_canonico, serializar_canonico
from boe_agent.dominio.errores import ErrorIngesta, RespuestaInvalida
from boe_agent.dominio.mascara import es_mascara_inicial

if TYPE_CHECKING:
    # Sólo para las anotaciones: importar `red.cliente` carga `httpx`, y hay
    # módulos que importan este y no salen a la red.
    from boe_agent.red.cliente import Cliente

BASE = "https://www.infosubvenciones.es/bdnstrans/api/"

TAXONOMIAS = (
    "finalidades", "instrumentos", "actividades", "regiones",
    "beneficiarios", "objetivos", "reglamentos", "sectores",
)

#: El endpoint de concesiones. Se guarda literal en cada fila de L0: la
#: constante y lo almacenado no pueden divergir.
ENDPOINT_CONCESIONES = "concesiones/busqueda"


def url_taxonomia(nombre: str) -> str:
    """URL del endpoint de taxonomía `nombre`, que debe estar en `TAXONOMIAS`.

    No incluye `vpd=GE`: quien haga la petición tiene que pasarlo como
    `params`. Una llamada directa a esta URL sin ese parámetro perdería el
    filtro de vertical en silencio."""
    if nombre not in TAXONOMIAS:
        raise ValueError(f"taxonomía desconocida: {nombre!r}; válidas: {TAXONOMIAS}")
    return f"{BASE}{nombre}"


def traer_taxonomia(cliente: Cliente, nombre: str) -> tuple[list[dict], str]:
    """Trae un endpoint de taxonomía y devuelve `(registros, url_efectiva)`.

    Estos endpoints devuelven un array JSON desnudo, no el sobre paginado, y
    por eso no se pide `exige_advertencia`. Si el cuerpo no es una lista,
    lanza `RespuestaInvalida` en vez de admitir una forma que ya no se entiende.

    Un array vacío tampoco se admite: ninguna de las ocho taxonomías está
    legítimamente vacía, así que `[]` con status 200 es un modo de fallo más.
    `db.taxonomias.cargar` lo rechaza también (`LoteVacio`), porque su guarda
    no puede depender de que los datos hayan llegado por aquí.

    La URL viaja con los datos porque es su procedencia. `url_taxonomia` no
    sirve: omite `vpd=GE` y describe otra petición."""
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
    """Aplana el árbol de `regiones` (anidado bajo `children`) a una lista de
    {id, descripcion, id_padre, nivel}, en orden de profundidad.

    `arbol` es la lista de raíces tal cual la devuelve el endpoint: BDNS trae
    varias (España y sus comunidades, pero también países fuera de España
    para proyectos transnacionales), no una sola.

    Un id repetido, en ramas distintas o por un ciclo, lanza `ValueError` en
    vez de recorrer indefinidamente o de perder información en silencio."""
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

    No se traducen nombres de parámetro: uno mal escrito no da error, da la
    tabla sin filtrar. `page` y `pageSize` van al final del dict para ganar
    sobre un filtro que use esos nombres por error."""
    url = f"{BASE}concesiones/busqueda"
    params = {**filtros, "page": 0, "pageSize": 1}
    return cliente.total_elements(url, params=params)


def contar_dia(cliente: Cliente, dia: date) -> int:
    """Cuenta las concesiones que BDNS declara para el día `dia` entero
    (`fechaDesde == fechaHasta`).

    Toma `date` y no una cadena para que un día generado por aritmética pase
    siempre por `_fecha_bdns`. BDNS no valida la fecha: un valor imposible
    como `32/13/2025` rueda hacia adelante y responde 200 con el conteo
    real de otro día."""
    fecha = _fecha_bdns(dia)
    return contar_concesiones(cliente, fechaDesde=fecha, fechaHasta=fecha)


# --------------------------------------------------- grandesbeneficiarios


#: El endpoint agregado por (entidad, ejercicio). Se guarda literal en
#: cualquier fila que lo cite: la constante y lo almacenado no pueden divergir.
ENDPOINT_GRANDES_BENEFICIARIOS = "grandesbeneficiarios/busqueda"

# Un registro de ese endpoint trae cuatro campos: `ayudaETotal`,
# `beneficiario`, `ejercicio` e `idPersona`. No hay campo de NIF: el NIF es
# el primer token de `beneficiario`, igual que en `concesiones/busqueda`.


class FiltroDeNifIgnorado(ErrorIngesta):
    """Se pidió `nifCif` y llegó una fila que no lo trae como primer token:
    el filtro no se está aplicando.

    Gemelo de `FiltroDeFechaIgnorado` para el otro filtro, y por el mismo
    motivo: si `nifCif` se descartara en silencio, la respuesta seguiría
    siendo válida en forma (sobre correcto, `advertencia` presente, 200) y se
    guardaría el agregado entero bajo la etiqueta de una entidad. Lo único
    que lo delata es que cada fila trae su `beneficiario` y el NIF es su
    primer token."""


def url_grandes_beneficiarios() -> str:
    return f"{BASE}{ENDPOINT_GRANDES_BENEFICIARIOS}"


def contar_grandes_beneficiarios(cliente: Cliente, **filtros) -> int:
    """Cuenta las filas de `grandesbeneficiarios` que cumplen `filtros`,
    reenviados tal cual.

    Es la única función del bloque que puede devolver 0 legítimamente: un
    `nifCif` bogus tiene que dar 0, no la tabla entera.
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

    Lanza `VentanaVacia` si la fuente declara 0 filas (un recuento que puede
    ser 0 se pide a `contar_grandes_beneficiarios`), `PaginacionIncompleta`
    con las guardas de `recorrer_dia`, `FiltroDeNifIgnorado` si se pidió
    `nifCif` y una fila no lo trae como primer token (o no trae
    `beneficiario` legible), `RespuestaInvalida` si el sobre o la huella
    `(idPersona, ejercicio)` de la primera fila no tienen la forma esperada y
    `ValueError` si `page_size < 1`, y deja pasar los errores de
    `Cliente.get_json_con_url` (`BloqueoWAF`, `ClienteParado`,
    `AusenciaEsperada` ante un 404, `httpx.TransportError` tras los
    reintentos).

    No es un generador, para que un `break` no salte las comprobaciones
    finales. El ritmo de las peticiones lo impone `cliente.Cliente`
    (`PAUSA_POR_DEFECTO`), para que haya un solo sitio donde cambiarlo.

    Por qué la regla de traer por día no le aplica, la huella y el rechazo del
    0: spec, «Walking `grandesbeneficiarios`».
    """
    if page_size < 1:
        raise ValueError(f"page_size debe ser >= 1, no {page_size}")

    nif_pedido = filtros.get("nifCif")
    url_base = url_grandes_beneficiarios()
    numero = 0
    total: int | None = None
    recibidos = 0
    #: huella del primer registro de cada página vista -> nº de página.
    primeros: dict[tuple, int] = {}

    while True:
        sobre, url = cliente.get_json_con_url(
            url_base,
            params={**filtros, "page": numero, "pageSize": page_size},
            exige_advertencia=True,
        )
        contenido, total_declarado = _leer_sobre(sobre, url)

        # Va antes que nada: después del `recibidos >= total` de abajo sería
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
                    # Sin la huella: la página está sin filtrar y su primera
                    # fila puede ser de una persona física, a quien su
                    # `idPersona` señala en BDNS.
                    f"la página {numero} empieza por la misma fila "
                    f"que la página {primeros[huella]}: se está "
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
    """`(idPersona, ejercicio)` de una fila: la clave natural del endpoint y
    lo único que delata una página repetida cuando no hay `id`."""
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
    `beneficiario`; si no, lanza `FiltroDeNifIgnorado`.

    Se compara el primer token en crudo y no `nif.extraer_nif`: se vigila que
    el servidor aplicara el filtro pedido, y eso se responde comparando lo
    pedido con lo recibido. Una expresión regular de NIF español añadiría una
    segunda razón por la que la comprobación puede fallar."""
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

    Un resultado vacío es un estado de error, no un dato: `totalElements: 0`
    con status 200 no se distingue de una fuente que falló. Sin esta guarda,
    `recibidos >= total` se cumple en la primera vuelta con `0 >= 0` y el
    recorrido devuelve un resumen de ceros con aspecto sano. Un día con cero
    concesiones puede existir de verdad; si hay que admitirlo, se registra
    explícitamente, sin ablandar esta guarda."""


class BeneficiarioAusente(ErrorIngesta):
    """Un registro de concesión no trae un `beneficiario` legible, así que
    no se puede decidir si es una persona física.

    De esta pregunta depende no persistir personas físicas de BDNS en ninguna
    capa, así que no admite valor por defecto. Con
    `registro.get("beneficiario", "")`, un renombrado del campo haría que
    ningún registro pareciera persona física y el día entero se escribiera con
    0 descartes. Se falla cerrado: "no hay decisión" no es "no es una persona
    física"."""


class FiltroDeFechaIgnorado(ErrorIngesta):
    """La respuesta trae registros cuya `fechaConcesion` no es el día
    pedido, o que no la traen.

    Si `fechaDesde` y `fechaHasta` se descartaran en silencio (el modo de
    fallo rector de esta API), se guardarían millones de registros del
    histórico bajo la etiqueta de un único día. Lo único que lo delata es la
    `fechaConcesion` de cada registro, comprobada en cada página.
    """


class PaginacionIncompleta(ErrorIngesta):
    """No se puede afirmar que el día se haya recorrido entero.

    Cuatro guardas: (1) la suma recibida no cuadra con
    `totalElements`, (2) una página llega vacía quedando registros, (3)
    `totalElements` cambia a mitad del recorrido, (4) una página empieza por
    el mismo registro que otra anterior. La razón de cada una: spec,
    «Incomplete pagination».
    """


class Reanudacion(NamedTuple):
    """Lo que hace falta saber de un día ya empezado para seguirlo sin volver
    a la página 0.

    La calcula `db.paginas_redactadas` (07-layers, «Resuming an interrupted
    day»); aquí sólo se compara. `pagina_control` es la última página
    almacenada, que se vuelve a pedir; `content_hash` y `descartados` son los
    suyos; `total_elements` es el que declaraban las páginas almacenadas;
    `recibidos_antes` es lo recibido por las páginas anteriores a ella.
    Ninguno tiene valor por defecto.

    Por qué una página de control y no un `desde_pagina`, y qué ve cada valor:
    spec, «Resuming a walk»."""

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

    Las dos juntas porque condicionan la misma decisión. Va sin mensaje
    porque con un `False` el recorrido no lanza: vuelve a empezar por la
    página 0. Cada comprobación caza lo que la otra no ve: un día que crece
    por el final deja la página de control intacta y sólo mueve el total; uno
    que se reordena conservando su tamaño deja el total intacto y sólo mueve
    el contenido."""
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
    pageSize=200 y la página 3 con pageSize=10000 son recortes distintos, y
    que lo lleve la propia página impide que se separen.

    `recibidos` es lo que trajo la respuesta y `len(registros)` lo que
    sobrevive al filtro. Hacen falta los dos: la paginación completa se mide
    contra lo recibido (lo que cuenta `totalElements`) y el contenido de L0 es
    lo superviviente. Medirla contra los supervivientes daría un día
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
    `datetime.date`, porque los formatos se parecen lo bastante para
    confundirse y el error no avisa: el formato ISO falla con HTTP 400, sin
    daño, pero día y mes intercambiados (`09/03/2026` en vez de `03/09/2026`)
    responde 200 con sobre válido de otro día distinto del pedido."""
    return dia.strftime("%d/%m/%Y")


def es_persona_fisica(registro: dict) -> bool:
    """¿Es `registro` la concesión a una persona física?

    La regla de BDNS (`docs/superpowers/specs/ingestion/05-scope-rules.md`):
    un `beneficiario` que empieza por la máscara es un nombre que la fuente
    decidió no publicar, y lo que la fuente oculta no se re-identifica ni se
    almacena.

    El prefijo lo decide `dominio.mascara.es_mascara_inicial`, la función que
    también usan `parseo/concesiones.py` y
    `db/concesiones_versionadas.py::_revisar_escribible`: los tres sitios
    donde esto importa (RGPD) no pueden discrepar. El porqué del `.strip()`
    está en ese módulo.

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
    se cuenta porque permite publicar "de los N registros del día, M eran
    personas físicas excluidas por alcance"."""
    supervivientes = [r for r in registros if not es_persona_fisica(r)]
    return supervivientes, len(registros) - len(supervivientes)


def _leer_sobre(sobre: object, url: str) -> tuple[list, int]:
    """Extrae `(content, totalElements)` comprobando que las dos claves
    existen y son del tipo esperado, para que un `KeyError` (que no es
    `ErrorIngesta`) no se escape al orquestador. El cliente HTTP ya
    garantiza que hay `advertencia`."""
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
    """Todo registro recibido tiene que ser del día pedido; si no, lanza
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

    Devuelve el resumen del recorrido: `paginas`, `desde_pagina`, `recibidos`,
    `registros` (supervivientes), `descartados` y `total_elements`.
    `paginas`, `recibidos`, `registros` y `descartados` cuentan sólo esta
    pasada, no la cobertura del día, que contesta
    `paginas_redactadas.cobertura`; `total_elements` es el que la fuente
    declara para el día entero. `desde_pagina` es la página por la que el
    recorrido acabó empezando: 0, salvo que se reanudara de verdad.

    Con una `Reanudacion` empieza en la página de control. Si no encaja, la
    abandona sin lanzar y recorre el día entero desde la página 0, con las
    cuatro guardas de `PaginacionIncompleta` intactas.

    Lanza `VentanaVacia` si la fuente declara 0 registros,
    `PaginacionIncompleta` si no se puede afirmar que el día esté entero,
    `FiltroDeFechaIgnorado` si llega un registro de otro día o sin
    `fechaConcesion`, `BeneficiarioAusente` si un registro no trae
    `beneficiario` legible, `RespuestaInvalida` si el sobre o el `id` del
    primer registro no tienen la forma esperada y `ValueError` si
    `page_size < 1`, y deja pasar los errores de `Cliente.get_json_con_url`
    (`BloqueoWAF`, `ClienteParado`, `AusenciaEsperada` ante un 404,
    `httpx.TransportError` tras los reintentos).

    No es un generador, para que quien consume no pueda saltar las
    comprobaciones finales. Las páginas se piden secuencialmente, sin
    concurrencia contra la API.

    Por qué reanudar, por qué no lanza al abandonar, cómo siguen valiendo las
    guardas y por qué un callback: spec, «Walking a day».
    """
    if page_size < 1:
        raise ValueError(f"page_size debe ser >= 1, no {page_size}")

    fecha = _fecha_bdns(dia)
    dia_iso = dia.isoformat()
    url_base = url_concesiones()

    #: La página por la que empieza el recorrido. Se guarda aparte de `numero`,
    #: que avanza, porque es lo que se informa al terminar.
    desde_pagina = 0 if reanudacion is None else reanudacion.pagina_control
    #: Lo recibido por las páginas anteriores a la de control, que esta pasada
    #: no pide. Entra en la comparación final.
    recibidos_antes = 0 if reanudacion is None else reanudacion.recibidos_antes

    numero = desde_pagina
    total: int | None = None
    recibidos = 0
    registros = 0
    descartados = 0
    #: id del primer registro de cada página vista -> número de página (punto 4
    #: de `PaginacionIncompleta`).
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

        # Va antes que nada: después del `recibidos >= total` de más abajo
        # sería inalcanzable, porque con total 0 esa condición se cumple en la
        # primera vuelta.
        if total_declarado == 0:
            raise VentanaVacia(
                f"la fuente declara 0 registros para la ventana {dia_iso} en "
                f"{url}: un resultado vacío es un estado de error, no un "
                f"dato. Si el día está legítimamente vacío, confírmalo "
                f"contra la fuente a mano; no se acepta en silencio"
            )

        # La página de control, y sólo ella: se vuelve a pedir para comprobar
        # que lo almacenado sigue describiendo esta ventana. Si no coincide,
        # la reanudación se abandona aquí, antes de llamar a `al_recibir`
        # (que escribe), y el recorrido vuelve a la página 0 con los
        # contadores a cero.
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
                    # Sin el `id`: la página está sin filtrar, su primer
                    # registro puede ser de una persona física y el mensaje
                    # acaba en `conteos_dia.error_accion`.
                    f"la página {numero} de {dia_iso} empieza por el mismo "
                    f"registro que la página "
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

        # Contra la ventana entera, no contra esta pasada: con `recibidos` a
        # secas, un recorrido reanudado en la página 200 daría el día por
        # completo con 20 páginas de 220.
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
