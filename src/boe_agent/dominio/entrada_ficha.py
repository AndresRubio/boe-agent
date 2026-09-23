"""Qué escribió quien pide una ficha: un NIF, algo enmascarado o un texto.

Capa `dominio/`: sólo stdlib y las dos hojas que ya definen lo que aquí se
reconoce -- `dominio/nif.py` (las formas de NIF) y `dominio/mascara.py` (el
carácter de máscara). Ni abre nada ni sale a la red.

Invariantes:
- Lo enmascarado se reconoce ANTES que cualquier forma de NIF y antes de
  cualquier búsqueda: `****0891*` no llega a los patrones y
  `****1234* NOMBRE APELLIDO` no llega a `buscar_entidades`.
- Un `*` en cualquier posición es `Enmascarado`, también un comodín como
  `fundaci*`: la búsqueda no usa comodines, y el mensaje del comando nombra
  las dos lecturas.
- Nunca se desenmascara ni se intenta completar un NIF.

Spec: `docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.1.
"""

from __future__ import annotations

from dataclasses import dataclass

from boe_agent.dominio import nif as formas
from boe_agent.dominio.mascara import contiene_mascara


@dataclass(frozen=True)
class Nif:
    """Una entrada con forma de NIF publicado, sin espacios y en mayúsculas."""

    valor: str


@dataclass(frozen=True)
class Enmascarado:
    """Una entrada con `*`: no identifica a nadie y no se busca."""


@dataclass(frozen=True)
class Texto:
    """Todo lo demás: un nombre que se busca, recortado de espacios."""

    valor: str


#: Las seis formas de `dominio/nif.py`, en su orden allí.
_FORMAS = (formas.DNI, formas.NIE, formas.CIF, formas.K, formas.L, formas.M)


def clasificar(texto: str) -> Nif | Enmascarado | Texto:
    """Clasifica lo que el usuario escribió. Lanza `ValueError` si `texto`
    queda vacío tras `strip()`. No sale a la red.

    Por qué la máscara va primero: un NIF enmascarado no identifica a una
    persona -- una misma máscara cubre a varios autónomos -- y agrupar por él
    sería perfilar personas físicas. Mirarla después de las formas de NIF
    dejaría que un día una forma nueva la aceptara."""
    recortado = texto.strip()
    if not recortado:
        raise ValueError("la entrada de la ficha no puede estar vacía")
    if contiene_mascara(recortado):
        return Enmascarado()
    compacto = "".join(recortado.split()).upper()
    if any(forma.match(compacto) for forma in _FORMAS):
        return Nif(compacto)
    return Texto(recortado)
