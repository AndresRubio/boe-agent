"""Los NIF de una línea, convertidos en enlaces a su ficha (diseño de la demo §4.2).

Capa `web/`. Un token se enlaza sólo si `dominio.entrada_ficha.clasificar` lo
da por `Nif` y no tiene forma de persona física (DW-11, decisión del dueño
2026-10-02): en la base de desarrollo hay DNI y NIE sin enmascarar, y una
demo compartida en pantalla no hace fichas de personas. Nada se desenmascara.

Una persona física es un NIF con forma de persona **y al menos un dígito**
(enmienda A1, 2026-10-05): `K`, `L` y `M` más siete alfanuméricos y una letra
casan con palabras de nueve letras (`MOVILIDAD`, `MUNICIPAL`, `LANZAROTE`), y
una palabra no es un NIF ni se enmascara ni se enlaza.
"""

import re

from markupsafe import Markup, escape

from boe_agent.dominio.entrada_ficha import Nif, clasificar
from boe_agent.dominio.mascara import MASCARA
from boe_agent.dominio.nif import tiene_forma_de_persona_fisica

#: Nueve alfanuméricos sueltos, con o sin el prefijo `nif:` de las claves; ni
#: pegados a otro alfanumérico ni a un `*` (una máscara no se trocea).
_TOKEN = re.compile(r"(?<![0-9A-Za-z*])(?:nif:)?([0-9A-Za-z]{9})(?![0-9A-Za-z*])")


def es_nif_de_persona(valor: str) -> bool:
    """`True` si `valor` es un NIF con forma de persona física y lleva algún
    dígito. Pura; un valor vacío es `False`.

    Por qué el dígito: sin él, nueve letras que empiezan por `K`, `L` o `M`
    (`MOVILIDAD`) pasarían por una persona y saldrían enmascaradas en medio de
    un texto. La regla vive aquí y no en `dominio/nif.py` (A1): es de lo que
    la demo pinta, no de lo que el dominio reconoce. `/ficha` (tarea 6) la
    importa."""
    if not valor.strip():
        return False
    entrada = clasificar(valor)
    return (
        isinstance(entrada, Nif)
        and tiene_forma_de_persona_fisica(entrada.valor)
        and any(c.isdigit() for c in entrada.valor)
    )


def es_enlazable(valor: str) -> bool:
    """`True` si `valor` es un NIF publicado que no es de una persona física.

    Por qué no basta `not es_nif_de_persona`: `MOVILIDAD` tiene forma de
    persona sin dígitos, no es persona y tampoco un NIF que enlazar; sólo se
    enlaza lo que `clasificar` da por `Nif` y no tiene forma de persona."""
    if not valor.strip():
        return False
    entrada = clasificar(valor)
    return isinstance(entrada, Nif) and not tiene_forma_de_persona_fisica(entrada.valor)


def enlazar(texto) -> Markup:
    """`texto` escapado, con cada NIF enlazable envuelto en un enlace a
    `/ficha/<NIF>`. `None` es la cadena vacía. Pura.

    Por qué en la web y no en los constructores de líneas: las líneas son
    las del comando, byte a byte (§4.3); el enlace es sólo cómo se pintan."""
    texto = "" if texto is None else str(texto)
    partes = []
    desde = 0
    for m in _TOKEN.finditer(texto):
        if not es_enlazable(m.group(1)):
            continue
        partes.append(escape(texto[desde:m.start()]))
        partes.append(
            Markup('<a href="/ficha/{}">{}</a>').format(m.group(1).upper(), m.group(0)))
        desde = m.end()
    partes.append(escape(texto[desde:]))
    return Markup("").join(partes)


def enmascarar_personas(texto) -> str:
    """`texto` con cada NIF de persona física (`es_nif_de_persona`) enmascarado
    como lo enmascara BDNS: `MASCARA` cuatro veces, sus caracteres 5.º a 8.º y
    otra `MASCARA` (`12345678Z` → `****5678*`). `None` es la cadena vacía. Pura.

    Por qué (DW-16, el dueño, 2026-10-05): en el chat el modelo puede listar o
    sumar por NIF; una persona física no sale en pantalla con su NIF entero.
    Se enmascara al pintar, no en la base: el evaluador compara las filas de
    verdad. Nunca se desenmascara nada."""
    texto = "" if texto is None else str(texto)

    def tapar(m: re.Match) -> str:
        valor = m.group(1)
        if not es_nif_de_persona(valor):
            return m.group(0)
        return m.group(0)[: m.start(1) - m.start(0)] + (
            MASCARA * 4 + valor.upper()[4:8] + MASCARA)

    return _TOKEN.sub(tapar, texto)


def para_el_chat(texto) -> Markup:
    """Lo que pinta una celda o la explicación del chat: primero se
    enmascaran las personas físicas (DW-16) y después se enlazan los NIF."""
    return enlazar(enmascarar_personas(texto))
