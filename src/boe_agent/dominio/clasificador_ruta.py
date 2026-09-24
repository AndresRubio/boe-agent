"""La ruta de concesión desde el título de una convocatoria (P5).

Una regex ordenada: la primera que casa decide; ninguna da `sin_determinar`.
Sólo biblioteca estándar, sin E/S.

Invariantes:
- `clasificar(...).clase` está siempre en `CLASES` (de `ruta_concesion`, sin
  redefinirlo).
- `VERSION` cambia con cualquier cambio de patrón u orden: la medida de
  prueba de `regex-v1` está fijada por un test y no se hereda (DP5-5).

Spec: `docs/superpowers/specs/2026-09-24-unidad-p5-clasificador-design.md`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from boe_agent.dominio.ruta_concesion import CLASES

METODO = "regex"
VERSION = "regex-v1"


@dataclass(frozen=True)
class Clasificacion:
    clase: str
    regla: str


def normalizar(titulo: str) -> str:
    """`casefold`, sin marcas diacríticas (NFKD) y con los espacios
    colapsados. La única normalización de títulos en Python; la de `0018`
    sirve a la búsqueda en SQL y no se comparte."""
    sin_marcas = "".join(
        c for c in unicodedata.normalize("NFKD", titulo) if not unicodedata.combining(c)
    )
    return " ".join(sin_marcas.casefold().split())


# Piezas compartidas, sobre el texto normalizado (castellano, catalán, gallego).

#: El instrumento es un convenio (conveni en catalán); `\b` deja fuera
#: "conveniencia".
_CONVENIO = r"\bconveni(?:o|os|s)?\b"

#: Concesión directa dicha con todas las letras (guía R2). Cada alternativa
#: exige "directa" pegada a concesión o subvención, así que la "Línea Directa
#: de Innovación" y las "ayudas directas" de la PAC no casan aquí (guía §3).
_DIRECTA = (
    r"\bconcess?io(?:n|nes)? direct(?:a|as|e|es)\b"  # concesión / concessió directa
    r"|\bsubv(?:\.|encion|enciones|encio|encions) direct(?:a|as|e|es)\b"
    r"|\bnominativ\w*"  # nominativa, -o, -as, -es, -ament, -amente
    r"|\bexcep?cional(?:es)?\b"  # también la errata "excecional"
    r"|\b(?:excluid|exceptuad|exent)\w* de (?:la )?conc[ou]rrencia\b"
    r"|\bsin conc[ou]rrencia\b"
)

#: R6: un único destinatario. La cabeza va en singular y la entidad también;
#: por eso "subvenciones a asociaciones" no casa (ni "subvenciones" ni
#: "asociaciones" terminan donde pide `\b`).
_CABEZA_SINGULAR = r"(?:subvencion|subvencio|subv\.|ayuda|axuda|aportacion|aportacio)"
_ENTIDAD_SINGULAR = (
    r"(?:asociacion|associacio|fundacion|fundacio|club|cofradia|confraria"
    r"|hermandad|germandat|federacion|federacio|parroquia|ampa|agrupacion|agrupacio"
    r"|orfeon|coral|banda|pena|consorcio|consorci|patronato|universidad|universitat"
    r"|cruz roja|caritas)"
)
#: Preposición y artículo opcionales ("a la", "al", "ao" gallego, "a l'" catalán).
_DESTINATARIO = r"(?:(?:a|al|ao|para|a favor de) )?(?:la |el |l['’`] ?)?"

#: (regla, patrón sobre el título normalizado, clase), en orden de precedencia
#: de la guía de P4 §1: convenio antes que directa, las trampas antes que la
#: palabra "directa", etc. El nombre de la regla sale en `Clasificacion.regla`.
_REGLAS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    # R1+D: un convenio que además dice que la subvención es directa sigue siendo convenio.
    ("R1+D", re.compile(rf"^(?=.*{_CONVENIO})(?=.*(?:{_DIRECTA}))"), "convenio"),
    # R1: el título nombra el instrumento como convenio.
    ("R1", re.compile(_CONVENIO), "convenio"),
    # R4, trampa de la guía §3: pagos directos de la PAC, antes que cualquier "directa".
    (
        "R4-PAC",
        re.compile(
            r"\bpagos directos\b"
            r"|\bayudas directas a la (?:agricultura|ganaderia)\b"
            r"|\bpago complementario\b.*\bjovenes\b"
        ),
        "concurrencia_competitiva",
    ),
    # R2: concesión directa explícita.
    ("R2", re.compile(_DIRECTA), "concesion_directa"),
    # R3: concurrencia competitiva explícita, concurso o premios (y sus formas catalanas).
    (
        "R3",
        re.compile(
            r"\bconc[ou]rrencia competitiva\b"
            r"|\bconcurs(?:o|os)?\b"
            r"|\bpremi(?:o|os|s)?\b"
        ),
        "concurrencia_competitiva",
    ),
    # R4: abierta pero no competitiva; va a la clase más cercana, marcada.
    ("R4", re.compile(r"\bconc[ou]rrencia no competitiva\b"), "concurrencia_competitiva"),
    # R5: asignaciones a grupos políticos o a partidos, fijadas sin convocatoria.
    (
        "R5",
        re.compile(
            r"\bgrup(?:o|os|s)? (?:politic|municipal|parlamentari)\w*"
            r"|\b(?:formaciones|partidos) politic\w*"
        ),
        "concesion_directa",
    ),
    # R6: una subvención, en singular, a una entidad nombrada en singular.
    (
        "R6",
        re.compile(rf"\b{_CABEZA_SINGULAR} {_DESTINATARIO}{_ENTIDAD_SINGULAR}\b"),
        "concesion_directa",
    ),
    # R7: convocatoria abierta a una clase de solicitantes (convoca, convocatoria, bases).
    (
        "R7",
        re.compile(
            r"\bconvo[cq]\w*"  # convoca(n), convocatoria, convoquen
            r"|\bbases (?:regulador|que rigen|especific|generales)\w*"
            r"|^bases\b|\bbbrr\b"
        ),
        "concurrencia_competitiva",
    ),
)

assert all(clase in CLASES for _, _, clase in _REGLAS)


def clasificar(titulo: str) -> Clasificacion:
    texto = normalizar(titulo)
    for regla, patron, clase in _REGLAS:
        if patron.search(texto):
            return Clasificacion(clase, regla)
    return Clasificacion("sin_determinar", "ninguna")
