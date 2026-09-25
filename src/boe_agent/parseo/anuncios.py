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
- No se guarda nada de la puja (valores de oferta, recuento de ofertas):
  decisión 16, `docs/superpowers/specs/storage/00-decisions.md`. `L0`
  conserva los bytes exactos, así que nada de esto se pierde de verdad.
- El procedimiento de adjudicación y el tipo de contrato salen del bloque
  `<analisis>` (S6b), hermano de `<metadatos>` bajo `<documento>`, código y
  texto tal y como se publican, sin mapear. Un `codigo=""` es `None`. No
  son datos de la puja: describen cómo contrató el comprador (decisión 16,
  nota del 2026-09-25).

Spec: `docs/superpowers/specs/storage/00-decisions.md`.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from typing import NamedTuple

from boe_agent.dominio.errores import ErrorIngesta

#: Versiona lo que produce este módulo a partir de bytes idénticos: sube
#: cuando cambia el cálculo de `fila_hash`, para que una fila reprocesada
#: con el mismo contenido no se lea como "modificada" sin motivo. `/4` (S6b,
#: 2026-09-25): el procedimiento y el tipo de contrato entran en la tupla.
PARSER_VERSION = "anuncios_l1/4"

#: La modalidad que adjudica. `Licitación` convoca y `Otros` es otra cosa.
MODALIDAD_ADJUDICA = "Formalización contrato"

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


class NoEsUnaFormalizacion(ErrorIngesta):
    """El documento no adjudica nada, y eso es legítimo (una licitación
    convoca, no adjudica).

    Por qué: un documento que legítimamente no trae lo que buscamos no puede
    llegar por la misma puerta que uno que no entendemos, así que es una
    señal propia y no una cuarentena ni una lista vacía.
    """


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
    son del anuncio y se repiten en cada lote.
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
    fila_hash: str


_PAR = re.compile(r"<dt>\s*([\d.]+)\)?\s*([^<]*?):?\s*</dt>\s*<dd>([^<]*)</dd>")
_IMPORTE = re.compile(r"([\d.]*\d,\d{2})\s*euros")
_DEPARTAMENTO = re.compile(r'<departamento\s+codigo="([^"]*)"\s*>([^<]*)</departamento>')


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
        for par in _PAR.finditer(bloque[1]):
            etiqueta, valor = par.group(2).strip(), par.group(3)
            if etiqueta == CAMPO_NOMBRE:
                nombre = valor.rstrip(".") or None
            elif CAMPO_NUTS in etiqueta:
                nuts = valor.strip().rstrip(".") or None
            elif "identificaci" in etiqueta.lower() and "fiscal" in etiqueta.lower():
                nif = valor.strip().rstrip(".") or None
    m = _DEPARTAMENTO.search(texto)
    if m is None:
        return nif, nombre, nuts, None, None
    return nif, nombre, nuts, m.group(1).strip() or None, m.group(2) or None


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


def _lote_de(clave: str) -> str | None:
    """El lote de una clave, o `None` si la clave no declara ninguno.

    `12.1` -> None (índice de campo). `12.1.1` -> `"1"` (lote 1).
    """
    partes = clave.split(".")
    return partes[1] if len(partes) >= 3 else None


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

    modalidad = re.search(r"<modalidad[^>]*>([^<]*)<", texto)
    if modalidad is None or modalidad.group(1).strip() != MODALIDAD_ADJUDICA:
        raise NoEsUnaFormalizacion(
            f"{documento_id}: modalidad "
            f"{modalidad.group(1).strip() if modalidad else 'ausente'!r}, "
            f"no {MODALIDAD_ADJUDICA!r}"
        )

    adjudicatarios = _bloque(texto, ETIQUETA_ADJUDICATARIOS)
    if adjudicatarios is None:
        return ContratoEnCuarentena(
            documento_id,
            "sin_adjudicatarios",
            f"adjudica y no trae un bloque {ETIQUETA_ADJUDICATARIOS!r}",
            None,
        )
    _, bloque_adj = adjudicatarios

    # Nombre y NIF viven en el mismo grupo de clave, así que se indexan por
    # su prefijo y no por su posición.
    nombres: dict[str, tuple[str | None, str, str | None]] = {}
    for par in _PAR.finditer(bloque_adj):
        clave, etiqueta, valor = par.group(1), par.group(2).strip(), par.group(3).strip()
        grupo = ".".join(clave.split(".")[:-1]) or clave
        lote = _lote_de(clave)
        anterior = nombres.get(grupo, (lote, "", None))
        if etiqueta == "Nombre":
            nombres[grupo] = (lote, valor.rstrip("."), anterior[2])
        elif "identificaci" in etiqueta.lower() and "fiscal" in etiqueta.lower():
            nombres[grupo] = (anterior[0], anterior[1], valor.rstrip(".") or None)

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
    importes: dict[str | None, Decimal] = {}
    for par in _PAR.finditer(valores[1]):
        if CAMPO_IMPORTE not in par.group(2).lower():
            continue
        cantidad = _importe(par.group(3))
        if cantidad is not None:
            importes[_lote_de(par.group(1))] = cantidad

    comprador = _poder_adjudicador(texto)
    analisis = (
        *_codigo_y_texto(raiz, ELEMENTO_PROCEDIMIENTO),
        *_codigo_y_texto(raiz, ELEMENTO_TIPO),
    )

    contratos = []
    for lote, nombre, nif in sorted(nombres.values(), key=lambda v: (v[0] or "", v[1])):
        importe = importes.get(lote)
        if importe is None:
            return ContratoEnCuarentena(
                documento_id,
                "sin_importe",
                f"el lote {lote!r} no trae un valor {CAMPO_IMPORTE!r}",
                {"adjudicatarios": len(nombres), "importes": len(importes)},
            )
        campos = (documento_id, lote, nombre, nif, importe, *comprador, *analisis)
        contratos.append(Contrato(*campos, _fila_hash(campos)))
    return contratos
