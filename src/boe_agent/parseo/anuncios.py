"""El parser de anuncios de contratación del BOE: XML dentro, contratos fuera.

Puro. No abre sockets, no toca la base de datos, no lee ficheros. Recibe el
texto que `l0_documentos` almacenó y devuelve o contratos o una cuarentena,
**nunca las dos cosas y nunca ninguna** -- la misma forma que
`parseo/concesiones.py` fijó para BDNS en la unidad 4.

## La regla: anclar en la etiqueta, heredar su raíz

`03-api-boe.md` lo midió sobre 176 anuncios y la unidad 8 lo remidió sobre los
47 comiteados: la etiqueta `Adjudicatarios` está en **29 de 29** formalizaciones
mientras su raíz numérica es `12` en 26 y `5` en 3. Un parser anclado en el
número pierde una de las dos familias -- históricamente el 11,4%, incluyendo
una adjudicación de 4,9 M€, sin levantar un error ni escribir una línea de log.

Y el número no sólo varía entre plantillas: en el mismo día, `5` es
*Adjudicatarios* en tres anuncios y *Códigos CPV* en catorce.

## La profundidad decide si hay lotes

    12.1)    Nombre     -> dos segmentos: índice de campo. NO hay lotes.
    12.1.1)  Nombre     -> tres: el segmento del MEDIO es el lote.

Lo mismo en los valores: `13.1`, `13.2` y `13.3` son las tres **clases** de
valor de un anuncio sin lotes, no tres lotes. Leer el segundo segmento como
número de lote convierte un anuncio de un lote en tres.

## De la puja no se lleva nada: ni valores ni recuento

**La razón de alcance, que es la que manda.** La decisión 16
(`specs/storage/00-decisions.md`) se titula *«winners and final amounts only»*
y nombra lo descartado: `valor_oferta_mayor_coste`, `valor_oferta_menor_coste`,
`numero_ofertas_recibidas` y `numero_ofertas_pymes`. El propietario la
reafirmó el 2026-09-17 en sus propios términos -- *saber a cuánto y a quién se
asigna el dinero, no cómo evolucionan las pujas*--. Lo que L1 guarda es el
adjudicatario y su importe; lo demás describe el proceso, no la asignación.

**Y una razón medida, independiente, para dos de las cuatro.** El bloque
`Valor de las ofertas` trae hasta tres campos y **no son comparables entre
sí**: medido sobre los 29, en 4 (13,8%) la seleccionada supera a la de *mayor*
coste, dos veces por órdenes de magnitud --627.792,00 € contra 32,45 €--. No
es un error, es un contrato a precio unitario: las ofertas son tarifas por
hora y la seleccionada es la adjudicación. Sumarlas entre anuncios suma
euros-por-hora con euros-por-contrato.

Las dos razones no se solapan del todo, y por eso están las dos escritas. La
medida podría caerse ante un corpus más limpio; la decisión no. Y la medida no
alcanzaba al **recuento** de ofertas, que es un entero perfectamente
comparable: `ofertas_recibidas` estuvo en `Contrato` y en `0010` hasta el
2026-09-17, porque esta unidad se argumentó desde la incomparabilidad sin
leer la decisión que ya lo había resuelto. Lo que cuesta está anotado en
`specs/postproceso/04-metricas.md` §*Removed by decision 16*: la tasa de
licitador único (33,1%) y su horquilla entre ministerios.

`l0_documentos` conserva los bytes exactos, así que no traer nada de esto no
pierde nada: vuelve la cifra falsa **imposible** en vez de desaconsejada, y
deja la vuelta atrás a un `ALTER TABLE` si el propietario reabre la 16.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from typing import NamedTuple

from boe_agent.dominio.errores import ErrorIngesta

#: Versiona lo que produce este módulo a partir de bytes idénticos.
#:
#: `/2` desde el 2026-09-17: al salir `ofertas_recibidas` cambia el
#: `fila_hash` de los mismos bytes. `0010` no está aplicada en ninguna base
#: persistente, pero una fila `/1` en una base de desarrollo se leería como
#: *modificada* sin nada que dijese por qué.
PARSER_VERSION = "anuncios_l1/2"

#: La modalidad que adjudica. `Licitación` convoca y `Otros` es otra cosa.
MODALIDAD_ADJUDICA = "Formalización contrato"

#: Las etiquetas de bloque en las que se ancla. Nunca un número.
ETIQUETA_ADJUDICATARIOS = "Adjudicatarios"
ETIQUETA_VALORES = "Valor de las ofertas"

#: El campo del bloque de valores que **sí** es un importe de contrato.
CAMPO_IMPORTE = "seleccionada"


class NoEsUnaFormalizacion(ErrorIngesta):
    """El documento no adjudica nada, y eso es legítimo.

    16 de los 47 anuncios comiteados son licitaciones: convocan, no adjudican.
    Es la lección de la unidad 7 aplicada aquí -- un documento que
    legítimamente no trae lo que buscamos no puede llegar por la misma puerta
    que uno que no entendemos-- y por eso es una señal propia y no una
    cuarentena ni una lista vacía.
    """


class ContratoEnCuarentena(NamedTuple):
    """Adjudica, y no se ha entendido. Se anota entero y se sigue."""

    documento_id: str
    invariante: str
    detalle: str
    parcial: dict | None


class Contrato(NamedTuple):
    """Una adjudicación: un lote de un anuncio, para un adjudicatario.

    Sin `importe` a secas, sin las ofertas de mayor y menor coste y sin el
    recuento de ofertas recibidas: ver el docstring del módulo. Los campos son
    un conjunto **cerrado**, y el test que lo cierra es una lista blanca --una
    negra sólo prohíbe los nombres que alguien previó--. El nombre es
    `importe_adjudicacion` y no `importe`
    para que nadie lo sume con el `importe` de `concesion`, que es una
    subvención y además ahí es SOLO DETALLE (`02-importes.md`).
    """

    documento_id: str
    lote: str | None
    adjudicatario_raw: str
    nif_adjudicatario: str | None
    importe_adjudicacion: Decimal
    fila_hash: str


_PAR = re.compile(r"<dt>\s*([\d.]+)\)?\s*([^<]*?):?\s*</dt>\s*<dd>([^<]*)</dd>")
_IMPORTE = re.compile(r"([\d.]*\d,\d{2})\s*euros")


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
        ET.fromstring(texto)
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
    # su prefijo (`12.1` o `12.1` dentro de `12.1.2`) y no por su posición.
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
        campos = (documento_id, lote, nombre, nif, importe)
        contratos.append(Contrato(*campos, _fila_hash(campos)))
    return contratos
