"""Lo que este proyecto sabe del BOE: URLs, forma de la respuesta, y cuándo
un 404 es una ausencia esperada.

Capa `fuentes/`. No abre sockets ni reintenta (eso es `red/cliente.py`) y no
lee dentro del documento (eso es el parseo).

Invariantes:
- Un resultado vacío es un estado de error, no un dato: una 5A presente y
  vacía, o un departamento sin items, se rechaza en voz alta.
- Un item puede llegar como lista o como objeto suelto según haya varios
  hermanos o uno.

Spec: docs/superpowers/specs/ingestion/03-api-boe.md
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
    edición, y en ella no hay anuncios de contratación. Legítimo y se repite
    (p. ej. días laborables sin 404 y sin ninguna sección `5A`).

    Por qué: sigue siendo una excepción y no un `[]` -- un resultado vacío es
    un estado de error, no un dato. Lo que distingue este caso de
    `SumarioIlegible` es cuál excepción llega, no un valor de retorno; el
    conductor trata ésta como día completo con cero anuncios.
    """


class SumarioIlegible(ErrorIngesta):
    """El sumario no tiene una forma que este proyecto conozca.

    Cubre `data.sumario.diario` ausente o inutilizable, un item sin
    `identificador`, un sumario que no declara el suyo, un departamento que
    no cuelga sus items ni de `item` ni de `texto` (o que no rinde ninguno),
    y una 5A que existe y no rinde ni un identificador: una sección presente
    y vacía no es un día tranquilo, es una forma que no entendemos.

    Por qué: separada de `SinSeccion5A` para que "la fuente no publicó nada
    que contratar" (día completo) y "nuestro recorrido está roto" (fallo)
    no lleguen idénticos al conductor.
    """


def _como_lista(valor) -> list:
    """Un nodo del sumario, siempre como lista.

    Por qué: el serializador del BOE emite una lista cuando hay varios
    hermanos y el objeto suelto cuando hay uno. Iterar el objeto suelto no
    levanta nada -- recorre sus claves, que son cadenas --, así que un
    filtro defensivo (`if isinstance(it, dict)`) se comería esos items en
    silencio en vez de fallar. Se aplica en los cuatro niveles (sección,
    departamento, `texto`, item) porque es propiedad del serializador, no
    de un nivel concreto.
    """
    if valor is None:
        return []
    return valor if isinstance(valor, list) else [valor]


def _items_del_departamento(departamento: dict) -> list:
    """Los items de un departamento de la 5A, venga como venga.

    Un departamento cuelga sus anuncios de `item`, o interpone un nivel
    `texto`. Lanza `SumarioIlegible` para cualquier otra forma, o si no
    rinde ningún item.

    Por qué: `departamento.get("item")` es silencioso -- da `None`,
    `_como_lista(None)` da `[]`, y un departamento con la forma equivocada no
    aportaría nada sin levantar nada. En un día mixto (algunos departamentos
    con `item`, otros con `texto`) eso perdería anuncios sin rastro, así que
    se enumera lo conocido (`item`, `texto`) y se rechaza lo demás en voz alta.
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

    Por qué: el sobre de error del BOE es XML bien formado
    (`<response><status><code>404`) con status 200, así que pasa entera la
    escalera de `red/cliente.py` -- ningún peldaño mira la forma de un
    cuerpo que no es JSON. Sin esto se guardaría un error como si fuera un
    anuncio, indistinguible de un dato.
    """


def url_sumario(dia: date) -> str:
    """La URL del sumario de un día. Toma un `date`, nunca una cadena."""
    return f"{BASE_DATOS_ABIERTOS}/{dia.strftime('%Y%m%d')}"


def url_anuncio(identificador: str) -> str:
    return f"{BASE_XML}?id={identificador}"


def es_ausencia_de_edicion(dia: date) -> bool:
    """Si un 404 en `dia` es una ausencia esperada o una anomalía.

    Por qué: la petición se hace siempre -- cerrar el día por calendario sin
    preguntar nunca descargaría una edición extraordinaria de domingo -- y
    esto no se ensancha a "cualquier 404 vale", que convertiría una caída
    del BOE en un día vacío en silencio.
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
