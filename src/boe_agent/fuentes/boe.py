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


class Seccion5AAusente(ErrorIngesta):
    """El sumario no trae una 5A utilizable.

    Es un error y no una lista vacía a propósito: el cuarto invariante del
    proyecto dice que un resultado sospechosamente vacío es un estado de
    error, no un dato. Devolver `[]` haría que un sumario cambiado de forma
    se contabilizara como "día sin contratos", que es exactamente la cifra
    silenciosamente falsa que este repositorio existe para no publicar.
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

    Se aplica en los tres niveles -- sección, departamento, item -- porque es
    una propiedad del serializador y no de `item`: el día con una sola
    sección, o con un solo departamento en la 5A, colapsaría igual, y no hay
    ninguna fixtura que lo contenga.
    """
    if valor is None:
        return []
    return valor if isinstance(valor, list) else [valor]


def identificadores_5a(sumario: dict) -> list[str]:
    """Los identificadores de anuncio de la sección 5A, en orden de sumario."""
    try:
        diario = _como_lista(sumario["data"]["sumario"]["diario"])
    except (KeyError, TypeError) as exc:
        raise Seccion5AAusente(f"el sumario no tiene la forma esperada: {exc}") from exc

    identificadores: list[str] = []
    for dia in diario:
        for seccion in _como_lista(dia.get("seccion")):
            if seccion.get("codigo") != SECCION_CONTRATACION:
                continue
            for departamento in _como_lista(seccion.get("departamento")):
                for item in _como_lista(departamento.get("item")):
                    ident = item.get("identificador") if isinstance(item, dict) else None
                    if not ident:
                        raise Seccion5AAusente(
                            f"un item de la 5A no trae identificador: {item!r}"
                        )
                    identificadores.append(ident)

    if not identificadores:
        raise Seccion5AAusente("el sumario no trae ningún anuncio en la sección 5A")
    return identificadores


def identificador_del_sumario(sumario: dict) -> str:
    """El identificador propio del sumario, p. ej. `BOE-S-2025-61`."""
    try:
        diario = _como_lista(sumario["data"]["sumario"]["diario"])
        return diario[0]["sumario_diario"]["identificador"]
    except (KeyError, IndexError, TypeError) as exc:
        raise Seccion5AAusente(f"el sumario no declara su identificador: {exc}") from exc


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
