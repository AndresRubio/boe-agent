"""El parser de anuncios de contratación del BOE: XML dentro, contratos fuera.

Capa `parseo/`. Puro: no abre sockets, no toca la base de datos, no lee
ficheros; recibe el texto que `l0_documentos` almacenó.

Invariantes:
- Devuelve contratos o una cuarentena, nunca las dos cosas y nunca ninguna
  (la lista de contratos no está nunca vacía).
- Se ancla en la etiqueta (`Adjudicatarios`, `Valor de las ofertas`), nunca
  en su raíz numérica: la raíz varía entre plantillas y hasta dentro del
  mismo día, la etiqueta no.
- La profundidad de la clave decide si hay lotes: `12.1)` (dos segmentos) es
  índice de campo, sin lote; `12.1.1)` (tres) trae el lote en el segmento
  del medio.
- El importe es el del contrato de cada adjudicatario (S9c): el grupo del
  adjudicatario y el del valor se casan por los segmentos entre la raíz y el
  campo (`L.C` en `12.L.C.f` y `13.L.C.f`), nunca por el orden ni por el
  texto «Contrato NN». Un lote con sólo valor de lote se lo da a cada uno.
- Sin lotes, las entradas de un mismo contrato comparten lote (S9d): si las
  cabeceras de segundo nivel del bloque de adjudicatarios son `Contrato
  <id>` (no `Lote`), las que nombran el mismo `<id>` llevan como lote el `N`
  más bajo de las que lo nombran; un `<id>` vacío no agrupa. Sólo cambia el
  lote; el importe se sigue casando por entrada, con su propio segmento.
- No se guarda nada de la puja (valores de oferta, recuento de ofertas):
  decisión 16, `docs/superpowers/specs/storage/00-decisions.md`. `L0`
  conserva los bytes exactos, así que nada de esto se pierde de verdad.
- El procedimiento de adjudicación y el tipo de contrato salen del bloque
  `<analisis>` (S6b), hermano de `<metadatos>` bajo `<documento>`, código y
  texto tal y como se publican, sin mapear. Un `codigo=""` es `None`. No
  son datos de la puja: describen cómo contrató el comprador (decisión 16,
  nota del 2026-09-25).
- El CPV sale de `<analisis>/<materias_cpv>` (A2): el texto tal cual y el
  código de cada línea (`NNNNNNNN etiqueta`), en su orden y con repetidos.
  Si una línea no vacía no empieza por ocho cifras y un espacio, los códigos
  son `None` y el texto se conserva: una lista a medias no pasa nunca por la
  entera. Sin elemento, o vacío, los dos son `None`.
- `es_pyme` (A3) es `True` cuando el grupo de ESE adjudicatario, en el
  bloque `Adjudicatarios`, trae el par sin etiqueta «El adjudicatario es una
  PYME.»; `None` en otro caso, que quiere decir «el anuncio no lo dice».
  **Nunca `False`**: la fuente no publica un no, y leer la ausencia como no
  afirmaría lo que no se publicó (decisión del dueño, 2026-10-16).

Spec: `docs/superpowers/specs/storage/00-decisions.md`.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from decimal import Decimal, InvalidOperation
from typing import NamedTuple

from boe_agent.dominio.errores import ErrorIngesta

#: Versiona lo que produce este módulo a partir de bytes idénticos: sube
#: cuando cambia el cálculo de `fila_hash`, para que una fila reprocesada
#: con el mismo contenido no se lea como "modificada" sin motivo. `/4` (S6b,
#: 2026-09-25): el procedimiento y el tipo de contrato entran en la tupla.
#: `/5` (S9c, 2026-10-01): el importe es el del contrato de cada
#: adjudicatario, no el último del lote; los mismos bytes dan otro importe
#: en un lote con contratos de valor distinto, y un anuncio con un contrato
#: sin valor pasa a cuarentena. `/6` (S9d, 2026-10-01): sin lotes, los
#: adjudicatarios de un mismo contrato comparten como lote el `N` más bajo de
#: sus entradas (un id vacío no agrupa); los mismos bytes de
#: `BOE-B-2025-385` dan otro lote al segundo. `/7` (A2+A3, 2026-10-16): el
#: CPV de `<materias_cpv>` (códigos y texto) y `es_pyme` entran en la tupla;
#: los mismos bytes dan otro `fila_hash` a cada fila. `/8` (ING-2,
#: 2026-11-17): los nombres que se leen del XML en crudo salen desescapados,
#: así que los mismos bytes con un `&amp;` dan otro nombre y otro `fila_hash`.
PARSER_VERSION = "anuncios_l1/8"

#: La modalidad que adjudica. `Licitación` convoca y `Otros` es otra cosa.
MODALIDAD_ADJUDICA = "Formalización contrato"

#: Las modalidades que dicen que el anuncio **no adjudica nada**. Una lista
#: blanca: una etiqueta que falta, vacía o con otro texto tampoco es una
#: formalización, pero no lo dice, y sobre ella el conductor no cierra
#: contratos ni cuarentenas (R-9, RV-2). Medido el 2026-11-16 sobre la última
#: observación de los 25.894 anuncios de L0 en 5433: 17.968 `Formalización
#: contrato`, 7.308 `Licitación`, 609 `Otros`, 5 `Adjudicación` y 4 vacías.
#: Ninguna `Licitación` trae bloque `Adjudicatarios`, y las 35 que nombran la
#: formalización en el título hablan de cuándo empezará el contrato. `Otros` es
#: el cajón de sastre y se queda fuera: entre sus anuncios hay una formalización
#: y una corrección de un adjudicatario, las dos con bloque `Adjudicatarios`, y
#: seis correcciones de una formalización anterior (las consultas, en
#: `docs/superpowers/specs/hechos-medidos.md`, *BOE announcement modalities on
#: 5433*).
MODALIDADES_SIN_ADJUDICACION = frozenset({"Licitación"})

#: Dónde se lee la modalidad: el texto del primer `<modalidad …>` hasta el `<`
#: siguiente, que `parsear` compara con `MODALIDAD_ADJUDICA` tras quitarle los
#: blancos. Constante y no un literal dentro de `parsear` porque `v_cobertura`
#: (`0032`, `formalizaciones de L0 sin contrato ni cuarentena`) repite la misma
#: prueba en SQL, y `tests/db/test_cobertura_texto.py` ata las dos copias.
PATRON_MODALIDAD = r"<modalidad[^>]*>([^<]*)<"

#: Las etiquetas de bloque en las que se ancla. Nunca un número.
ETIQUETA_ADJUDICATARIOS = "Adjudicatarios"
ETIQUETA_VALORES = "Valor de las ofertas"

#: El campo del bloque de valores que **sí** es un importe de contrato.
CAMPO_IMPORTE = "seleccionada"

#: El comprador: la etiqueta de su bloque y los dos campos suyos que se
#: reconocen por nombre. El NIF se reconoce como el del adjudicatario, por
#: «identificación» y «fiscal», porque la fuente escribe esa etiqueta igual
#: en los dos bloques.
ETIQUETA_PODER_ADJUDICADOR = "Poder adjudicador"
CAMPO_NOMBRE = "Nombre"
CAMPO_NUTS = "NUTS"

#: Los dos elementos de `<analisis>` que se guardan (S6b), como rutas del
#: árbol XML. Se leen del árbol y no con una expresión regular: están en
#: `<analisis>`, hermano de `<metadatos>` y fuera del texto libre, y
#: `parsear` ya construye el árbol para validar el documento. La ruta
#: empieza en `analisis/` a propósito: un `<tipo>` o un `<procedimiento>`
#: en otro sitio no es éste.
ELEMENTO_PROCEDIMIENTO = "analisis/procedimiento"
ELEMENTO_TIPO = "analisis/tipo"

#: El CPV (A2, diseño A2+A3 DA2-1): el único que publican todas las
#: formalizaciones (1.238 de 1.238 en enero y febrero de 2025, diseño §2), en
#: el mismo `<analisis>` y por el mismo motivo leído del árbol. Los códigos de
#: ocho cifras del texto libre (bloque «Códigos CPV», 90,6%) no se leen: A2b.
ELEMENTO_CPV = "analisis/materias_cpv"

#: La frase con la que el BOE marca a un adjudicatario PYME (A3), sin el punto
#: final que la fuente escribe en cada `<dd>`. Va en un par sin etiqueta del
#: grupo del adjudicatario: `<dt>12.1.13) </dt><dd>El adjudicatario es una
#: PYME.</dd>`, o `5.13)` en la plantilla B.
FRASE_PYME = "El adjudicatario es una PYME"


class NoEsUnaFormalizacion(ErrorIngesta):
    """El documento no se lee como una formalización. Para una licitación eso
    es legítimo: convoca, no adjudica.

    Por qué: un documento que legítimamente no trae lo que buscamos no puede
    llegar por la misma puerta que uno que no entendemos, así que es una
    señal propia y no una cuarentena ni una lista vacía.

    `modalidad` es el texto leído sin blancos, o `None` si el documento no
    trae la etiqueta. `dice_que_no_adjudica` sólo es cierto para una de
    `MODALIDADES_SIN_ADJUDICACION`: sobre una etiqueta que falta, vacía,
    `Otros` o que no conocemos, la señal dice que el anuncio no se lee como formalización, no
    que no adjudique, y quien cierra contratos o cuarentenas por ella (el
    conductor, R-9 y RV-2) necesita distinguirlo.
    """

    def __init__(self, mensaje: str, *, modalidad: str | None) -> None:
        super().__init__(mensaje)
        self.modalidad = modalidad

    @property
    def dice_que_no_adjudica(self) -> bool:
        return self.modalidad in MODALIDADES_SIN_ADJUDICACION


class ContratoEnCuarentena(NamedTuple):
    """Adjudica, y no se ha entendido. Se anota entero y se sigue."""

    documento_id: str
    invariante: str
    detalle: str
    parcial: dict | None


class Contrato(NamedTuple):
    """Una adjudicación: un lote de un anuncio, para un adjudicatario.

    Por qué: sin las ofertas de mayor/menor coste ni el recuento de ofertas
    (ver docstring del módulo). El campo es `importe_adjudicacion`, no
    `importe`, para que nadie lo sume con el `importe` de `concesion` (una
    subvención, otro concepto). El procedimiento y el tipo de contrato (S6b)
    y el CPV (A2) son del anuncio y se repiten en cada lote; `es_pyme` (A3)
    es del adjudicatario, y sólo `True` o `None`.
    """

    documento_id: str
    lote: str | None
    adjudicatario_raw: str
    nif_adjudicatario: str | None
    importe_adjudicacion: Decimal
    nif_organo: str | None
    organo_raw: str | None
    nuts_organo: str | None
    departamento_codigo: str | None
    departamento_raw: str | None
    procedimiento_codigo: str | None
    procedimiento_raw: str | None
    tipo_contrato_codigo: str | None
    tipo_contrato_raw: str | None
    cpv_codigos: tuple[str, ...] | None
    cpv_raw: str | None
    es_pyme: bool | None
    fila_hash: str


_PAR = re.compile(r"<dt>\s*([\d.]+)\)?\s*([^<]*?):?\s*</dt>\s*<dd>([^<]*)</dd>")
#: Una referencia de las que un parser de XML resuelve: las cinco entidades
#: predefinidas y las numéricas. No es `html.unescape`, que además convierte
#: entidades de HTML y alguna sin el punto y coma. `[0-9]` y no `\d`, por lo
#: mismo que en `_LINEA_CPV`.
_REFERENCIA = re.compile(r"&(?:(amp|lt|gt|quot|apos)|#([0-9]+)|#x([0-9a-fA-F]+));")
_ENTIDADES = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}
_IMPORTE = re.compile(r"([\d.]*\d,\d{2})\s*euros")
#: Una línea de `<materias_cpv>` legible: ocho cifras ASCII y un espacio al
#: principio. `[0-9]` y no `\d`, que en Python admite cifras de otras
#: escrituras.
_LINEA_CPV = re.compile(r"([0-9]{8}) ")
_DEPARTAMENTO = re.compile(r'<departamento\s+codigo="([^"]*)"\s*>([^<]*)</departamento>')
#: Una cabecera de segundo nivel de un bloque (`12.1) Contrato esDONES/1:`,
#: `12.1) Lote 1:`): raíz, `N`, qué es `N` y el resto del rótulo. Es un
#: encabezado y no un par: su `<dd>` lleva un `<dl>` dentro, así que `_PAR`
#: no la ve.
_CABECERA = re.compile(r"<dt>\s*(\d+)\.(\d+)\)\s*(Contrato|Lote)\b([^<]*)</dt>")


def _desescapar(texto: str) -> str:
    """El texto como lo daría un parser de XML, una sola vez: `&amp;amp;` es
    `&amp;`. El documento ya pasó por `ET.fromstring`, así que toda referencia
    numérica es de un carácter legal.

    Por qué: lo que se lee del XML en crudo con una regex (`_pares`,
    `_DEPARTAMENTO`) llega con el transporte puesto, y `*_raw` es lo que se
    publicó (ING-2). Los campos que salen del árbol ya vienen resueltos."""

    def resolver(m: re.Match[str]) -> str:
        if m.group(1):
            return _ENTIDADES[m.group(1)]
        return chr(int(m.group(2)) if m.group(2) else int(m.group(3), 16))

    return _REFERENCIA.sub(resolver, texto)


def _pares(texto: str) -> Iterator[tuple[str, str, str]]:
    """`(clave, etiqueta, valor)` de cada `<dt>`/`<dd>` de `texto`, en orden y
    ya desescapados. Los tres lectores de pares pasan por aquí, así que
    ninguno ve el transporte del XML."""
    for par in _PAR.finditer(texto):
        yield _desescapar(par.group(1)), _desescapar(par.group(2)), _desescapar(par.group(3))


def _bloque(texto: str, etiqueta: str) -> tuple[str, str] | None:
    """`(raíz, contenido)` del `<dd>` que sigue al `<dt>` de esa etiqueta.

    Se cuenta la profundidad en vez de usar un `.*?`: el bloque contiene
    `<dd>` anidados y un no-voraz cerraría en el primero de dentro, justo
    antes de los datos.
    """
    m = re.search(rf"<dt>\s*(\d+)\.\s*{re.escape(etiqueta)}[^<]*</dt>\s*<dd>", texto)
    if m is None:
        return None
    profundidad = 1
    for cierre in re.finditer(r"</?dd\b[^>]*>", texto[m.end() :]):
        profundidad += -1 if cierre.group(0).startswith("</") else 1
        if profundidad == 0:
            return m.group(1), texto[m.end() : m.end() + cierre.start()]
    return m.group(1), texto[m.end() :]


def _poder_adjudicador(
    texto: str,
) -> tuple[str | None, str | None, str | None, str | None, str | None]:
    """El comprador: `(nif, nombre, nuts, departamento_codigo, departamento)`.

    Cada nivel que la fuente no publicó vale `None`, nunca `""`, y un anuncio
    sin bloque devuelve los cinco a `None`: la ausencia de comprador es un
    dato legítimo, no un defecto. El punto final que la fuente escribe en cada
    `<dd>` no entra en el valor; el espacio final de un nombre sí, porque
    `organo_raw` es lo que se publicó.

    Por qué: el bloque se busca por su etiqueta y no por su raíz numérica,
    como el de adjudicatarios, porque la raíz varía entre plantillas. El
    departamento se lee de los metadatos porque es el único sitio donde
    está: el bloque del texto no lo trae.
    """
    nif = nombre = nuts = None
    bloque = _bloque(texto, ETIQUETA_PODER_ADJUDICADOR)
    if bloque is not None:
        for _, etiqueta, valor in _pares(bloque[1]):
            etiqueta = etiqueta.strip()
            if etiqueta == CAMPO_NOMBRE:
                nombre = valor.rstrip(".") or None
            elif CAMPO_NUTS in etiqueta:
                nuts = valor.strip().rstrip(".") or None
            elif "identificaci" in etiqueta.lower() and "fiscal" in etiqueta.lower():
                nif = valor.strip().rstrip(".") or None
    m = _DEPARTAMENTO.search(texto)
    if m is None:
        return nif, nombre, nuts, None, None
    return nif, nombre, nuts, _desescapar(m.group(1)).strip() or None, _desescapar(m.group(2)) or None


def _codigo_y_texto(raiz: ET.Element, ruta: str) -> tuple[str | None, str | None]:
    """`(codigo, texto)` del elemento de `<analisis>` en `ruta`, o
    `(None, None)` si el anuncio no lo trae.

    Cada mitad que la fuente dejó vacía vale `None`, nunca `""`: la fuente
    escribe `<procedimiento codigo=""/>` cuando no da procedimiento (3 de 29
    formalizaciones de la fixtura), y `0026` rechaza la cadena vacía. El
    código se recorta de espacios; el texto no, porque `*_raw` es lo que se
    publicó.

    Por qué no se mapea el código a una lista cerrada: un día, dos códigos
    y el vacío no enseñan el vocabulario (decisión 4 del dueño, diseño S6b
    §6)."""
    elemento = raiz.find(ruta)
    if elemento is None:
        return None, None
    codigo = (elemento.get("codigo") or "").strip() or None
    return codigo, elemento.text or None


def _cpv(raiz: ET.Element) -> tuple[tuple[str, ...] | None, str | None]:
    """`(codigos, texto)` del `<materias_cpv>` de `<analisis>`.

    El texto es el del elemento tal cual (`*_raw`), `None` si falta o está
    vacío o sólo trae blancos. Es el texto entero, hijos incluidos
    (`itertext`), no sólo el de antes del primer hijo: medido, ninguno trae
    hijos, pero `.text` cortaría ahí la lista. Los códigos son las ocho
    cifras del principio de cada línea no vacía, en el orden publicado y con
    los repetidos. Si una línea no vacía
    no empieza por ocho cifras y un espacio, o no hay ninguna línea con algo,
    los códigos son `None` y el texto se queda: nunca una tupla vacía, que
    `0034` rechaza, ni una lista a medias que se lea como la entera.

    Por qué no se mira qué códigos existen: dos meses de anuncios no enseñan
    el vocabulario, el mismo motivo que el de `_codigo_y_texto`."""
    elemento = raiz.find(ELEMENTO_CPV)
    texto = "".join(elemento.itertext()) if elemento is not None else None
    if not texto or not texto.strip():
        return None, None
    lineas = [linea for linea in texto.split("\n") if linea.strip()]
    legibles = [_LINEA_CPV.match(linea) for linea in lineas]
    if not legibles or any(m is None for m in legibles):
        return None, texto
    return tuple(m.group(1) for m in legibles if m is not None), texto


def _lote_de(clave: str) -> str | None:
    """El lote de una clave, o `None` si la clave no declara ninguno.

    `12.1` -> None (índice de campo). `12.1.1` -> `"1"` (lote 1).
    """
    partes = clave.split(".")
    return partes[1] if len(partes) >= 3 else None


def _lote_de_cada_contrato(raiz: str, bloque: str) -> dict[str, str]:
    """`{N: lote}` de un bloque de adjudicatarios sin lotes: cada entrada
    `raiz.N) Contrato <id>` lleva el `N` más bajo de las que nombran el mismo
    `<id>` (sin los espacios de los extremos ni el `:` final). Un `<id>`
    vacío no es igual a ningún otro: esa entrada conserva su `N`. Vacío si
    alguna cabecera de segundo nivel es `Lote` o si no hay ninguna: entonces
    el lote es el de la clave (`_lote_de`).

    Por qué el identificador y no el importe: dos contratos distintos pueden
    imprimir la misma cifra, y el identificador es lo que el BOE usa para
    decir «este contrato» (`BOE-B-2025-385`: dos adjudicatarios de
    `esDONES/2024/0001`, que con un lote por entrada se contaban dos veces).
    Por qué el más bajo: ya es el lote de la fila del primer adjudicatario,
    así que sólo se mueven los demás, y no depende del orden del texto.
    Por qué sólo con cabeceras `Contrato`: con `Lote` hay lotes de verdad y
    el segmento de la clave es el lote; medido, ningún anuncio mezcla las dos
    (diseño S9d §1). Por qué un `<id>` vacío no agrupa: no dice qué contrato
    es, y fundir dos entradas sin él en un lote contaría su dinero una vez
    sin que el BOE lo diga. Enero y febrero de 2025 no traen ninguno, pero
    eso es una medida y no una garantía.
    """
    cabeceras = [
        (m.group(2), m.group(3), m.group(4).strip().removesuffix(":").strip())
        for m in _CABECERA.finditer(bloque)
        if m.group(1) == raiz
    ]
    if not cabeceras or any(tipo != "Contrato" for _, tipo, _ in cabeceras):
        return {}
    primero: dict[str, str] = {}
    for n, _, identificador in sorted(cabeceras, key=lambda c: int(c[0])):
        if identificador:
            primero.setdefault(identificador, n)
    return {n: primero.get(identificador, n) for n, _, identificador in cabeceras}


def _grupo(clave: str) -> str:
    """La clave sin su último segmento, que es el índice de campo:
    `12.1.2.1` -> `"12.1.2"`, `12.1` -> `"12"`."""
    return ".".join(clave.split(".")[:-1]) or clave


def _segmentos(grupo: str) -> str:
    """Lo que hay entre la raíz y el campo: `12.1.2` -> `"1.2"`,
    `12.1` -> `"1"`, `12` -> `""`.

    Por qué sin la raíz: es lo que dice de qué lote y de qué contrato es un
    campo, y es lo único que el bloque de adjudicatarios y el de valores
    comparten. La raíz es otra en cada bloque (12 y 13) y cambia entre
    plantillas (`5` en la plantilla B), así que compararla no casaría nunca.
    """
    return ".".join(grupo.split(".")[1:])


def _importe_del_contrato(
    segmentos: str, importes: dict[str, Decimal]
) -> tuple[Decimal | None, str | None]:
    """`(importe, segmentos del valor usado)` de un adjudicatario, o
    `(None, None)` si su contrato no trae valor.

    Primero el valor de su propio grupo (`L.C` con `L.C`, `L` con `L`, `""`
    con `""`). Si no lo hay y el adjudicatario está dentro de un contrato
    (`L.C`), el valor de su lote (`L`, el primer segmento de los suyos),
    **sólo** si ese lote no trae ningún valor por contrato.

    Por qué el lote sale de los segmentos y no del `lote` del contrato: S9d
    agrupa en un lote las entradas de un mismo contrato sin lotes, y con
    claves más hondas (`12.N.1.f`) el lote agrupado llevaría a cada
    adjudicatario al valor de la primera entrada en vez de al suyo.

    Por qué no se cae al del lote cuando hay valores por contrato: si el BOE
    publica un valor por contrato y el de éste falta, darle el de otro
    contrato o el del lote es inventarle un importe. Por qué sí cuando no los
    hay: un lote con un valor para todos sus contratos es lo que el parser
    hacía antes de S9c y lo que la fuente dice.
    """
    if segmentos in importes:
        return importes[segmentos], segmentos
    if "." not in segmentos:
        return None, None
    lote = segmentos.split(".")[0]
    if any(s.startswith(f"{lote}.") for s in importes):
        return None, None
    if lote in importes:
        return importes[lote], lote
    return None, None


def _importe(valor: str) -> Decimal | None:
    m = _IMPORTE.search(valor)
    if m is None:
        return None
    try:
        return Decimal(m.group(1).replace(".", "").replace(",", "."))
    except InvalidOperation:
        return None


def _fila_hash(campos: tuple) -> str:
    """sha256 de lo normalizado, para detectar un cambio de parser.

    Misma pareja que en `concesion`: `content_hash` sobre el crudo (lo tiene
    L0) y `fila_hash` sobre lo que este módulo produce.
    """
    crudo = "\x1f".join("" if c is None else str(c) for c in campos)
    return hashlib.sha256(crudo.encode("utf-8")).hexdigest()


def parsear(texto: str, documento_id: str) -> list[Contrato] | ContratoEnCuarentena:
    """Los contratos de un anuncio, uno por adjudicatario y lote.

    Levanta `NoEsUnaFormalizacion` si el documento no adjudica. Devuelve
    `ContratoEnCuarentena` si adjudica y no se entiende. La lista que devuelve
    **nunca está vacía**: el cuarto invariante dice que un resultado vacío es
    un estado de error y no un dato.
    """
    try:
        raiz = ET.fromstring(texto)
    except ET.ParseError as exc:
        return ContratoEnCuarentena(documento_id, "xml_ilegible", str(exc), None)

    encontrada = re.search(PATRON_MODALIDAD, texto)
    modalidad = encontrada.group(1).strip() if encontrada else None
    if modalidad != MODALIDAD_ADJUDICA:
        raise NoEsUnaFormalizacion(
            f"{documento_id}: modalidad "
            f"{modalidad if modalidad is not None else 'ausente'!r}, "
            f"no {MODALIDAD_ADJUDICA!r}",
            modalidad=modalidad,
        )

    adjudicatarios = _bloque(texto, ETIQUETA_ADJUDICATARIOS)
    if adjudicatarios is None:
        return ContratoEnCuarentena(
            documento_id,
            "sin_adjudicatarios",
            f"adjudica y no trae un bloque {ETIQUETA_ADJUDICATARIOS!r}",
            None,
        )
    raiz_adj, bloque_adj = adjudicatarios
    # Sin lotes, las entradas de un mismo contrato van a un lote (S9d).
    lote_del_contrato = _lote_de_cada_contrato(raiz_adj, bloque_adj)

    # Nombre, NIF y la frase PYME viven en el mismo grupo de clave, así que se
    # indexan por su prefijo y no por su posición: la frase cae en la fila de
    # su adjudicatario y en ninguna otra (A3). El prefijo es también lo que
    # casa al adjudicatario con el valor de su contrato (`_segmentos`).
    nombres: dict[str, tuple[str | None, str, str | None, bool | None]] = {}
    for clave, etiqueta, valor in _pares(bloque_adj):
        etiqueta, valor = etiqueta.strip(), valor.strip()
        grupo = _grupo(clave)
        lote = _lote_de(clave)
        if lote is not None:
            lote = lote_del_contrato.get(lote, lote)
        anterior = nombres.get(grupo, (lote, "", None, None))
        if etiqueta == "Nombre":
            nombres[grupo] = (lote, valor.rstrip("."), anterior[2], anterior[3])
        elif "identificaci" in etiqueta.lower() and "fiscal" in etiqueta.lower():
            nombres[grupo] = (anterior[0], anterior[1], valor.rstrip(".") or None, anterior[3])
        elif not etiqueta and valor.removesuffix(".") == FRASE_PYME:
            nombres[grupo] = (anterior[0], anterior[1], anterior[2], True)

    nombres = {g: v for g, v in nombres.items() if v[1]}
    if not nombres:
        return ContratoEnCuarentena(
            documento_id,
            "sin_adjudicatarios",
            f"el bloque {ETIQUETA_ADJUDICATARIOS!r} no trae ningún 'Nombre'",
            None,
        )

    valores = _bloque(texto, ETIQUETA_VALORES)
    if valores is None:
        return ContratoEnCuarentena(
            documento_id,
            "sin_importe",
            f"adjudica y no trae un bloque {ETIQUETA_VALORES!r}",
            {"adjudicatarios": len(nombres)},
        )
    # Por grupo y no por lote (S9c): un lote de acuerdo marco trae un valor
    # por contrato, y por lote sólo quedaría el último.
    importes: dict[str, Decimal] = {}
    for clave, etiqueta, valor in _pares(valores[1]):
        if CAMPO_IMPORTE not in etiqueta.lower():
            continue
        cantidad = _importe(valor)
        if cantidad is not None:
            importes[_segmentos(_grupo(clave))] = cantidad

    comprador = _poder_adjudicador(texto)
    analisis = (
        *_codigo_y_texto(raiz, ELEMENTO_PROCEDIMIENTO),
        *_codigo_y_texto(raiz, ELEMENTO_TIPO),
        *_cpv(raiz),
    )

    asignados = {
        grupo: _importe_del_contrato(_segmentos(grupo), importes)
        for grupo in nombres
    }
    # Los valores que no casan con ningún adjudicatario: se cuentan para el
    # `parcial` de la cuarentena (diseño S9c §2.2).
    sin_adjudicatario = len(set(importes) - {usado for _, usado in asignados.values()})

    contratos = []
    ordenados = sorted(nombres.items(), key=lambda gv: (gv[1][0] or "", gv[1][1]))
    for grupo, (lote, nombre, nif, es_pyme) in ordenados:
        importe, _ = asignados[grupo]
        if importe is None:
            return ContratoEnCuarentena(
                documento_id,
                "sin_importe",
                f"el lote {lote!r} no trae un valor {CAMPO_IMPORTE!r} para el "
                f"contrato {grupo!r}",
                # Recuentos, nunca cifras: decisión 16.
                {
                    "adjudicatarios": len(nombres),
                    "importes": len(importes),
                    "importes_sin_adjudicatario": sin_adjudicatario,
                },
            )
        campos = (documento_id, lote, nombre, nif, importe, *comprador, *analisis, es_pyme)
        contratos.append(Contrato(*campos, _fila_hash(campos)))
    return contratos
