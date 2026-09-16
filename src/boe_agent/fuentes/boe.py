"""Lo que este proyecto sabe del BOE: URLs, forma de la respuesta, y cuándo
un 404 es una ausencia esperada.

No abre sockets ni reintenta -- eso es `red/cliente.py` -- y no lee dentro del
documento -- eso es la unidad 8.
"""

import xml.etree.ElementTree as ET
from datetime import date

from boe_agent.dominio.errores import ErrorIngesta

#: La sección de anuncios de contratación del BOE.
SECCION_CONTRATACION = "5A"

BASE_DATOS_ABIERTOS = "https://www.boe.es/datosabiertos/api/boe/sumario"
BASE_XML = "https://www.boe.es/diario_boe/xml.php"

#: La raíz de un anuncio. El sobre de error del BOE usa `response`.
RAIZ_DOCUMENTO = "documento"

#: `date.weekday()`: el domingo es 6.
DOMINGO = 6


class SinSeccion5A(ErrorIngesta):
    """El sumario está bien formado y no trae sección 5A: el día publicó
    edición, y en ella no hay anuncios de contratación.

    Es legítimo, está medido y se repite. **2025-01-01, medido 2026-09-16**:
    miércoles corriente, HTTP 200, sumario `BOE-S-2025-1` con las secciones
    `1`, `2A`, `2B` y `3` y ninguna `5A`. No es domingo y no hay 404 que lo
    excuse, así que `es_ausencia_de_edicion` dice `False` con razón: la
    ausencia no es del día, es de la sección.

    Sigue siendo una excepción y no un `[]` -- el cuarto invariante no se
    toca: un resultado vacío es un estado de error, no un dato. Lo que
    distingue este caso del otro es **cuál** excepción llega, no un valor de
    retorno. El conductor la trata como día completo con cero anuncios.
    """


class SumarioIlegible(ErrorIngesta):
    """El sumario no tiene una forma que este proyecto conozca.

    Cubre `data.sumario.diario` ausente o inutilizable, un item sin
    `identificador`, un sumario que no declara el suyo, **un departamento que
    no cuelga sus items ni de `item` ni de `texto`** (o que no rinde ninguno),
    y **una 5A que existe y no rinde ni un identificador**: una sección
    presente y vacía no es un día tranquilo, es una forma que no entendemos.

    Antes esto y `SinSeccion5A` eran la misma excepción, `Seccion5AAusente`,
    cuyo nombre describía el caso legítimo y cuyo comportamiento era el del
    defecto. Con una sola clase, "la fuente no publicó nada que contratar" y
    "nuestro recorrido está roto" llegaban idénticos al conductor, y un día
    real y recurrente se leía como el defecto que la excepción existe para
    cazar. Separarlas es lo único que permite dar por completo el primero sin
    dar por completo el segundo.
    """


def _como_lista(valor) -> list:
    """Un nodo del sumario, siempre como lista.

    El serializador del BOE emite una lista cuando hay varios hermanos y el
    objeto suelto cuando hay uno. Medido 2026-09-16 sobre `item`: 7 de 15
    departamentos del 2025-03-12 y 6 de 14 del 2025-06-11 lo traen suelto.

    Iterar el objeto suelto no levanta nada: recorre sus **claves**, que son
    cadenas. De ahí que el recorrido ingenuo (`it["identificador"]`) se caiga
    con TypeError y el defensivo (`if isinstance(it, dict)`) se coma el 15,2 %
    del día en silencio. **Es el defensivo el que pierde datos**, y en
    revisión esa línea se lee como prudencia.

    Se aplica en los cuatro niveles -- sección, departamento, `texto`, item --
    porque es una propiedad del serializador y no de `item`: el día con una
    sola sección, o con un solo departamento en la 5A, colapsaría igual, y no
    hay ninguna fixtura que lo contenga.
    """
    if valor is None:
        return []
    return valor if isinstance(valor, list) else [valor]


def _items_del_departamento(departamento: dict) -> list:
    """Los items de un departamento de la 5A, venga como venga.

    **Un departamento cuelga sus anuncios de `item`, o interpone un nivel
    `texto`.** Medido 2026-09-16 sobre cuatro sumarios cacheados:

    | día | deps 5A | con `texto` | items directos | items bajo `texto` |
    |---|---:|---:|---:|---:|
    | 2025-03-12 | 15 | 0 | 46 | 0 |
    | 2025-06-11 | 14 | 0 | 58 | 0 |
    | 2025-08-15 | 1 | 1 | 0 | 1 |
    | 2025-01-01 | 0 | 0 | 0 | 0 (sin 5A) |

    El 2025-08-15 el único departamento trae exactamente
    `['codigo', 'nombre', 'texto']`; los 29 de los otros dos días traen
    `['codigo', 'item', 'nombre']`. Los dos días sobre los que se escribió la
    §1.1 contienen **cero** casos de esta forma: no era cuestión de mirar
    aquellas fixturas con más cuidado, la forma no estaba en ellas.

    Es la §1.1 un nivel más arriba y, como allí, **es silencioso**:
    `departamento.get("item")` da `None`, `_como_lista(None)` da `[]` y el
    departamento no aporta nada sin levantar nada. El 2025-08-15 se salvó por
    suerte -- todos sus departamentos eran así, el total salió vacío y saltó
    la guarda de 5A vacía --; en un día mixto el total no sale vacío, no salta
    nada y los anuncios bajo `texto` se pierden sin rastro.

    De ahí la otra mitad: se **enumera** lo conocido y se rechaza lo demás en
    voz alta, nombrando las claves que traía. `get("item") or nada` es
    justamente lo que convirtió una forma desconocida en un cero.
    """
    claves = sorted(departamento)
    if departamento.get("item") is not None:
        items = _como_lista(departamento["item"])
    elif departamento.get("texto") is not None:
        items = []
        for texto in _como_lista(departamento["texto"]):
            if not isinstance(texto, dict) or texto.get("item") is None:
                raise SumarioIlegible(
                    "un `texto` de un departamento de la 5A no trae `item`: "
                    f"claves {sorted(texto) if isinstance(texto, dict) else texto!r}"
                )
            items.extend(_como_lista(texto["item"]))
    else:
        raise SumarioIlegible(
            "un departamento de la 5A no trae ni `item` ni `texto`: "
            f"claves {claves}"
        )
    if not items:
        raise SumarioIlegible(
            f"un departamento de la 5A no rinde ningún item: claves {claves}"
        )
    return items


def identificadores_5a(sumario: dict) -> list[str]:
    """Los identificadores de anuncio de la sección 5A, en orden de sumario."""
    try:
        diario = _como_lista(sumario["data"]["sumario"]["diario"])
    except (KeyError, TypeError) as exc:
        raise SumarioIlegible(f"el sumario no tiene la forma esperada: {exc}") from exc
    if not diario:
        raise SumarioIlegible("el sumario no trae ningún diario")

    hay_5a = False
    identificadores: list[str] = []
    for dia in diario:
        for seccion in _como_lista(dia.get("seccion")):
            if seccion.get("codigo") != SECCION_CONTRATACION:
                continue
            hay_5a = True
            for departamento in _como_lista(seccion.get("departamento")):
                for item in _items_del_departamento(departamento):
                    ident = item.get("identificador") if isinstance(item, dict) else None
                    if not ident:
                        raise SumarioIlegible(
                            f"un item de la 5A no trae identificador: {item!r}"
                        )
                    identificadores.append(ident)

    # El reparto. Se mira si la sección **existe**, no si la lista salió
    # vacía: son los dos hechos distintos que antes se confundían en uno.
    if not hay_5a:
        raise SinSeccion5A(
            "el sumario no trae sección 5A: día publicado sin anuncios de "
            "contratación (medido el 2025-01-01)"
        )
    if not identificadores:
        raise SumarioIlegible(
            "la sección 5A existe y no rinde ningún identificador: una 5A "
            "presente y vacía no es un día tranquilo, es una forma desconocida"
        )
    return identificadores


def identificador_del_sumario(sumario: dict) -> str:
    """El identificador propio del sumario, p. ej. `BOE-S-2025-61`."""
    try:
        diario = _como_lista(sumario["data"]["sumario"]["diario"])
        return diario[0]["sumario_diario"]["identificador"]
    except (KeyError, IndexError, TypeError) as exc:
        raise SumarioIlegible(f"el sumario no declara su identificador: {exc}") from exc


class DocumentoInesperado(ErrorIngesta):
    """Lo descargado no es un anuncio.

    El sobre de error del BOE es XML bien formado
    (`<response><status><code>404`), así que con un status 200 pasaría entera
    la escalera de `red/cliente.py`: después del peldaño 2 no queda ningún
    peldaño que mire la forma de un cuerpo que no es JSON. Guardarlo sería
    almacenar un error como si fuera un anuncio, con su hash y su
    procedencia, indistinguible de un dato.

    Mirar la etiqueta raíz es conocimiento de la fuente, así que vive aquí y
    no en `red/`. No es parsear: lee el elemento documento y nada de dentro.
    """


def url_sumario(dia: date) -> str:
    """La URL del sumario de un día. Toma un `date`, nunca una cadena."""
    return f"{BASE_DATOS_ABIERTOS}/{dia.strftime('%Y%m%d')}"


def url_anuncio(identificador: str) -> str:
    return f"{BASE_XML}?id={identificador}"


def es_ausencia_de_edicion(dia: date) -> bool:
    """Si un 404 en `dia` es una ausencia esperada o una anomalía.

    La petición se hace **siempre**: cerrar el día por calendario sin
    preguntar cumpliría "los domingos no dan error" con cero peticiones y no
    descargaría jamás una edición extraordinaria de domingo. La ausencia se
    observa, no se supone.

    Y no se ensancha a "cualquier 404 vale": eso convierte una caída del BOE,
    o una URL mal montada, en un día vacío en silencio.
    """
    return dia.weekday() == DOMINGO


def exigir_documento(texto: str, identificador: str) -> None:
    """Levanta si `texto` no es un anuncio del BOE."""
    try:
        raiz = ET.fromstring(texto)
    except ET.ParseError as exc:
        raise DocumentoInesperado(f"{identificador}: el cuerpo no es XML: {exc}") from exc
    if raiz.tag != RAIZ_DOCUMENTO:
        raise DocumentoInesperado(
            f"{identificador}: la raíz es <{raiz.tag}>, no <{RAIZ_DOCUMENTO}>"
        )
