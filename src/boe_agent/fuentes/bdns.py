"""Fuente BDNS (infosubvenciones.es): taxonomías y conteo de concesiones.

BDNS descarta en silencio los parámetros de consulta que no reconoce: una
petición con un filtro mal escrito no falla, devuelve HTTP 200 con la tabla
entera sin filtrar. Por eso los nombres de filtro de `contar_concesiones` se
reenvían tal cual el llamante los pase — nunca se inventan aquí — y la
prueba diferencial (`tests/test_filtros_diferenciales.py`) es el único
mecanismo que confirma que un filtro sigue filtrando.

Ver docs/superpowers/specs/ingestion/02-api-bdns.md
"""

from boe_agent.http import Cliente, RespuestaInvalida

BASE = "https://www.infosubvenciones.es/bdnstrans/api/"

TAXONOMIAS = (
    "finalidades", "instrumentos", "actividades", "regiones",
    "beneficiarios", "objetivos", "reglamentos", "sectores",
)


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
