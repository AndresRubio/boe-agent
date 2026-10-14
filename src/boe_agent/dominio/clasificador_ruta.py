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
from typing import NamedTuple

from boe_agent.dominio.ruta_concesion import CLASES, Par, conjunto_evaluable

METODO = "regex"
VERSION = "regex-v1"


@dataclass(frozen=True)
class Clasificacion:
    """La clase de un título y la regla que la decidió.

    `clase` está en `CLASES`; `regla` es el código de la guía de P4 (`R1`,
    `R1+D`, `R2`...`R7`, `R4-PAC` para la trampa de la PAC) o `"ninguna"`,
    para poder compararla con el prefijo de `nota` de las etiquetas."""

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
    r"|\bde (?:forma|manera) directa\b"
    r"|\b(?:concedid|otorgad|adjudicad)\w* directamente\b"
    r"|\bnominativ\w*"  # nominativa, -o, -as, -es, -ament, -amente
    r"|\bexcepcional(?:es)?\b"
    r"|\b(?:excluid|exceptuad|exent)\w* de (?:la )?conc[ou]rrencia\b"
    r"|\bsin conc[ou]rrencia\b"
)

#: R6: un único destinatario. La cabeza va en singular y la entidad también;
#: por eso "subvenciones a asociaciones" no casa (ni "subvenciones" ni
#: "asociaciones" terminan donde pide `\b`).
_CABEZA_SINGULAR = r"(?:subvencion|subvencio|subv\.|ayuda|axuda|aportacion|aportacio)"
_ENTIDAD_SINGULAR = (
    # Organizaciones privadas y del tercer sector.
    r"(?:asociacion|associacio|fundacion|fundacio|club|cofradia|confraria"
    r"|hermandad|germandat|federacion|federacio|parroquia|ampa|agrupacion|agrupacio"
    r"|sociedad|societat|cooperativa|colegio|entidad|entitat|comunidad|comunitat"
    r"|orfeon|coral|banda(?! ancha)|pena|cruz roja|caritas"
    # Organismos públicos que reciben una subvención.
    r"|ayuntamiento|ajuntament|concello|diputacion|diputacio|mancomunidad|mancomunitat"
    r"|comarca|consorcio|consorci|patronato|universidad|universitat)"
)
#: Preposición y artículo opcionales ("a la", "al", "ao" gallego, "a l'"
#: catalán). Por qué: muchos títulos ponen el destinatario sin preposición
#: ("SUBVENCIÓN COFRADÍA …"). No incluye "para": introduce la finalidad
#: ("para la sociedad de la información"), no el destinatario.
_DESTINATARIO = r"(?:(?:a|al|ao|a favor de) )?(?:la |el |l['’`] ?)?"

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
            r"\bpagos? directos?\b"
            r"|\bayudas directas a la (?:agricultura|ganaderia)\b"
            r"|\b(?:pago|ayuda) complementari[oa]\b.*\bjovenes agricultor"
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
            r"|\bconcurs(?:o|os)?\b(?! de (?:acreedores|creditors))"
            r"|\bpremi(?:o|os|s)?\b"
        ),
        "concurrencia_competitiva",
    ),
    # R4: abierta pero no competitiva; va a la clase más cercana, marcada.
    ("R4", re.compile(r"\bconc[ou]rrencia non? competitiva\b"), "concurrencia_competitiva"),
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
            # convoca(n), convocar, convocatoria(s); gallego convócase(n);
            # catalán convoquen, convocatòries. No "convocadas" ni "convocante".
            r"\bconvoca(?:n|r|se|nse|toria|torias|tories)?\b|\bconvoquen\b"
            r"|\bbases (?:regulador|que rigen|especific|generales)\w*"
            r"|^bases\b|\bbbrr\b"  # BBRR: la abreviatura de "bases reguladoras"
        ),
        "concurrencia_competitiva",
    ),
)

assert all(clase in CLASES for _, _, clase in _REGLAS)


def clasificar(titulo: str) -> Clasificacion:
    """La primera regla de `_REGLAS` que casa con el título normalizado
    decide; si ninguna casa, `sin_determinar` con regla `"ninguna"` (R8)."""
    texto = normalizar(titulo)
    for regla, patron, clase in _REGLAS:
        if patron.search(texto):
            return Clasificacion(clase, regla)
    return Clasificacion("sin_determinar", "ninguna")


ESTRATOS_EVALUADOS = ("ESTADO", "AUTONOMICA", "LOCAL", "OTROS", "TODOS")
ORDEN_CLASES = tuple(sorted(CLASES))


class Evaluacion(NamedTuple):
    """La medida de un estrato (o de todos): la matriz etiquetada × predicha y,
    por clase, precisión y exhaustividad como pares; y la cuota directa
    etiquetada frente a la predicha.

    Por qué: pares, nunca tasas sueltas (la regla del reportero de P7); una
    precisión sobre cero predicciones es `0/0`, no 0 %."""

    estrato: str
    filas: int
    matriz: dict[tuple[str, str], int]
    precision: dict[str, Par]
    exhaustividad: dict[str, Par]
    directa_etiquetada: Par
    directa_predicha: Par


def _medir_estrato(estrato: str, pares: list[tuple[str, str]]) -> Evaluacion:
    matriz = {(a, b): 0 for a in ORDEN_CLASES for b in ORDEN_CLASES}
    for etiquetada, predicha in pares:
        matriz[(etiquetada, predicha)] += 1
    precision, exhaustividad = {}, {}
    for clase in ORDEN_CLASES:
        aciertos = matriz[(clase, clase)]
        predichas = sum(matriz[(a, clase)] for a in ORDEN_CLASES)
        etiquetadas = sum(matriz[(clase, b)] for b in ORDEN_CLASES)
        precision[clase] = Par(aciertos, predichas, f"predichas {clase} en {estrato}")
        exhaustividad[clase] = Par(aciertos, etiquetadas, f"etiquetadas {clase} en {estrato}")
    filas = len(pares)
    poblacion = f"convocatorias de {estrato}"
    return Evaluacion(
        estrato, filas, matriz, precision, exhaustividad,
        Par(sum(1 for a, _ in pares if a == "concesion_directa"), filas, poblacion),
        Par(sum(1 for _, b in pares if b == "concesion_directa"), filas, poblacion),
    )


def evaluar(etiquetas, clasificar=clasificar) -> tuple[Evaluacion, ...]:
    """Mide `clasificar` contra las filas etiquetadas de `etiquetas`, por
    estrato en el orden de `ESTRATOS_EVALUADOS` y para todos juntos.

    Lanza `ConjuntoSinEtiquetar` (vía `conjunto_evaluable`) si un estrato no
    exento tiene menos de 30 etiquetas: ninguna precisión sobre cinco filas."""
    evaluables = conjunto_evaluable(etiquetas)
    pares: list[tuple[str, str, str]] = []
    for e in evaluables:
        assert e.ruta_concesion is not None  # conjunto_evaluable sólo devuelve filas etiquetadas
        pares.append((e.nivel1, e.ruta_concesion, clasificar(e.convocatoria).clase))
    salida = [
        _medir_estrato(estrato, [(a, b) for n, a, b in pares if n == estrato])
        for estrato in ESTRATOS_EVALUADOS[:-1]
    ]
    salida.append(_medir_estrato("TODOS", [(a, b) for _, a, b in pares]))
    return tuple(salida)
