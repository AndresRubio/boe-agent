"""Los NIF de una línea, convertidos en enlaces a su ficha (diseño de la demo §4.2).

Capa `web/`. Un token se enlaza sólo si `dominio.entrada_ficha.clasificar` lo
da por `Nif` y no tiene forma de persona física (DW-11, decisión del dueño
2026-10-02): en la base de desarrollo hay DNI y NIE sin enmascarar, y una
demo compartida en pantalla no hace fichas de personas. Nada se desenmascara.

Una persona física es un NIF con forma de persona **y al menos un dígito**
(enmienda A1, 2026-10-05): `K`, `L` y `M` más siete alfanuméricos y una letra
casan con palabras de nueve letras (`MOVILIDAD`, `MUNICIPAL`, `LANZAROTE`), y
una palabra no es un NIF ni se enmascara ni se enlaza.

La máscara sólo tapa lo que se pinta. Lo que un visitante busca en `/buscar` y
`/ficha?q=` lo mira antes `es_busqueda_de_persona` (DEM-1, 2026-11-17): la búsqueda
casa el texto crudo, y una cifra adivinada no ha de confirmarse.

La línea de registro del chat lleva una máscara más ancha,
`enmascarar_para_el_registro`: también los correos, teléfonos e IBAN que el
visitante teclee (2026-11-03). La pantalla y la base no la usan.
"""

import re
import unicodedata
from collections.abc import Callable

from markupsafe import Markup, escape

from boe_agent.dominio.entrada_ficha import Nif, clasificar
from boe_agent.dominio.mascara import MASCARA
from boe_agent.dominio.nif import tiene_forma_de_persona_fisica

#: Nueve alfanuméricos sueltos, con o sin el prefijo `nif:` de las claves; ni
#: pegados a otro alfanumérico ni a un `*`. Sólo para `enlazar`: lo que se
#: enlaza no cambia con la revisión de la máscara de abajo.
_TOKEN = re.compile(r"(?<![0-9A-Za-z*])(?:nif:)?([0-9A-Za-z]{9})(?![0-9A-Za-z*])")

#: Los prefijos que se pegan a un NIF y se quedan, como se escribieron, delante
#: de su máscara: `ES` (C7, 2026-10-17) y, desde la revisión adversaria de
#: 2026-10-18, `NIF`, `DNI` y `NIE`; en cualquier caja (`ES12345678Z` →
#: `ES****5678*`, `dni12345678z` → `dni****5678*`).
_PREFIJO = r"(?:[Ee][Ss]|[Nn][Ii][FfEe]|[Dd][Nn][Ii])"

#: Lo que tapa `enmascarar_personas` tras los separadores: nueve alfanuméricos
#: sueltos, con `nif:` o un `_PREFIJO` delante. Un `*` es un borde como otro
#: cualquiera (revisión de 2026-10-18): el negrita de markdown, `**12345678Z**`,
#: dejaba el NIF entero. Una máscara sigue sin trocearse: sus cuatro cifras van
#: entre `*` y no forman nueve alfanuméricos con nada.
_TOKEN_A_TAPAR = re.compile(
    rf"(?<![0-9A-Za-z])(?P<prefijo>(?:nif:)?{_PREFIJO}?)([0-9A-Za-z]{{9}})(?![0-9A-Za-z])")

#: Un DNI o un NIE escrito con separadores (`12.345.678-Z`, `12345678 Z`,
#: `X-1234567-L`): puntos entre los dígitos y guion ante la letra (y tras la
#: `X`, `Y` o `Z` del NIE). El espacio ante la letra sólo vale con los dígitos
#: sin puntos y una mayúscula que puede cerrar un DNI: si no, una cifra seguida
#: de «y», «o» o «a» (`12.345.678 y 11.000.000`) saldría tapada. Sólo sirve
#: para enmascarar: nunca se enlaza lo que no es un NIF tal cual (DW-16).
#:
#: Desde C7 (2026-10-17), dos formas más. El prefijo `ES` pegado (`ES12345678Z`,
#: `esx1234567l`), en cualquier caja, que queda como se escribió delante de la
#: máscara (`ES****5678*`), igual que `nif:`. Y los ocho dígitos del DNI en
#: grupos de 2, 3 y 3 o de 4 y 4 separados por espacios o guiones (`12 345 678`,
#: `1234 5678`, `12-345-678`), con la letra pegada o tras un guion
#: (`12 345 678Z`, `12-345-678-Z`).
#:
#: Desde la revisión adversaria (2026-10-18): un `*` es un borde
#: (`**12345678Z**`); el NIE admite un espacio tras la `X`, `Y` o `Z` y, ante la
#: letra, el espacio con una mayúscula de control también en minúscula la
#: inicial (`X 1234567L`, `X 1234567-L`, `x 1234567 L`); un punto puede ir ante
#: la letra (`12.345.678.Z`, `12345678.Z`); los grupos de 2, 3 y 3 admiten comas
#: (`12,345,678Z`); y los prefijos son los de `_PREFIJO`.
#:
#: El residuo, a propósito: un grupo, un espacio y una letra no se tapan
#: (`12 345 678 Z`, `1234 5678 Z`, `12.345.678 Z`, ni `12345678 z` en
#: minúscula). En un título en mayúsculas, una cifra de ocho dígitos seguida de
#: «Y», «A» o «E» como palabra saldría tapada. Ninguna de esas formas está en los
#: datos (diseño C1 a C8, §1); quien la teclea ve lo que tecleó.
#:
#: Tampoco se tapan, y se sabe (revisión de 2026-10-18): las cifras que no son
#: ASCII (`１２３４５６７８Ｚ` de ancho completo, `١٢٣٤٥٦٧٨Z` arábigas), los
#: separadores que no son espacio, guion, punto o coma (el espacio duro U+00A0,
#: el de ancho cero U+200B, el tabulador, la raya corta U+2013) y una letra
#: pegada a otra palabra. Taparlas pide normalizar el texto igual en Python y en
#: SQL antes de casar, y la gemela en SQL (`[0-9]` es ASCII) no lo hace. Ninguna
#: está en los datos (medido en 5433 el 2026-10-18, 75 columnas de texto).
#:
#: Los bordes no cambian, así que un IBAN (`ES` y 22 dígitos) no casa. La gemela
#: en SQL es `demo_chat.enmascarar` (`despliegue/roles_demo.sql`): las dos casan
#: lo mismo, y un test las compara.
_LETRA_DE_CONTROL = "TRWAGMYFPDXBNJZSQVHLCKE"
_CON_SEPARADORES = re.compile(
    rf"(?<![0-9A-Za-z])(?P<prefijo>{_PREFIJO})?(?:"
    r"[0-9](?:\.?[0-9]){7}[-.]?[A-Za-z]"
    r"|[XYZxyz][- ]?[0-9](?:\.?[0-9]){6}[-.]?[A-Za-z]"
    rf"|(?:[XYZxyz][- ]?[0-9]{{7}}|[0-9]{{8}}) [{_LETRA_DE_CONTROL}]"
    r"|(?:[0-9]{2}[-, ][0-9]{3}[-, ][0-9]{3}|[0-9]{4}[- ][0-9]{4})-?[A-Za-z]"
    r")(?![0-9A-Za-z])"
)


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


def enlazar(texto, *, sin_enlace: frozenset[str] = frozenset()) -> Markup:
    """`texto` escapado, con cada NIF enlazable envuelto en un enlace a
    `/ficha/<NIF>`, salvo los de `sin_enlace` (en mayúsculas), que quedan como
    texto. `None` es la cadena vacía. Pura.

    Por qué en la web y no en los constructores de líneas: las líneas son
    las del comando, byte a byte (§4.3); el enlace es sólo cómo se pintan.

    Por qué `sin_enlace` (DW-17, el dueño, 2026-10-05): el NIF de un órgano
    de contratación es texto, nunca un enlace; su ficha enseñaría lo que
    *ganó*, y 179 de 185 órganos no tienen nada ahí. Quién son lo sabe la app
    (lee `organo`), no esta función."""
    texto = "" if texto is None else str(texto)
    partes = []
    desde = 0
    for m in _TOKEN.finditer(texto):
        if not es_enlazable(m.group(1)) or m.group(1).upper() in sin_enlace:
            continue
        partes.append(escape(texto[desde:m.start()]))
        partes.append(
            Markup('<a href="/ficha/{}">{}</a>').format(m.group(1).upper(), m.group(0)))
        desde = m.end()
    partes.append(escape(texto[desde:]))
    return Markup("").join(partes)


def nifs_enlazables(texto, *, sin_enlace: frozenset[str] = frozenset()) -> tuple[str, ...]:
    """Los NIF de `texto` que `enlazar` convertiría en enlace, en mayúsculas,
    en su orden y una vez cada uno. `None` es la cadena vacía. Pura.

    Por qué (C13, diseño 2026-10-19 §5): la tarjeta del chat ofrece la ficha de
    cada NIF de la pregunta, con las mismas reglas que cualquier otro enlace:
    ninguna persona física (DW-11) ni órgano de contratación (DW-17)."""
    texto = "" if texto is None else str(texto)
    nifs = (m.group(1).upper() for m in _TOKEN.finditer(texto) if es_enlazable(m.group(1)))
    return tuple(dict.fromkeys(nif for nif in nifs if nif not in sin_enlace))


def _enmascarado(valor: str) -> str:
    """La máscara de BDNS de un NIF ya en mayúsculas y sin separadores."""
    return MASCARA * 4 + valor[4:8] + MASCARA


def enmascarar_personas(texto) -> str:
    """`texto` con cada NIF de persona física (`es_nif_de_persona`) enmascarado
    como lo enmascara BDNS: `MASCARA` cuatro veces, sus caracteres 5.º a 8.º y
    otra `MASCARA` (`12345678Z` → `****5678*`). También el escrito con puntos,
    guiones o espacios (`12.345.678-Z`, `12 345 678-Z`): se tapa el texto entero
    que casó. Un prefijo `ES` pegado se queda delante (`ES****5678*`).
    `None` es la cadena vacía. Pura.

    Por qué (DW-16, el dueño, 2026-10-05): en el chat el modelo puede listar o
    sumar por NIF; una persona física no sale en pantalla con su NIF entero.
    Se enmascara al pintar, no en la base: el evaluador compara las filas de
    verdad. Nunca se desenmascara nada."""
    texto = "" if texto is None else str(texto)

    def tapar_con_separadores(m: re.Match) -> str:
        prefijo = m.group("prefijo") or ""
        valor = re.sub(r"[-., ]", "", m.group(0)[len(prefijo):]).upper()
        return prefijo + _enmascarado(valor) if es_nif_de_persona(valor) else m.group(0)

    def tapar(m: re.Match) -> str:
        valor = m.group(2)
        if not es_nif_de_persona(valor):
            return m.group(0)
        return m.group("prefijo") + _enmascarado(valor.upper())

    return _TOKEN_A_TAPAR.sub(tapar, _CON_SEPARADORES.sub(tapar_con_separadores, texto))


#: Un trozo de lo buscado tal como el analizador de PostgreSQL podría guardarlo en
#: un lexema: letras, cifras, puntos y guiones seguidos (`X-1.234.567-L`). Sólo para
#: `_lleva_un_cuerpo`.
_TROZO_DE_BUSQUEDA = re.compile(r"[0-9A-Za-z.\-]+")

#: El cuerpo de un NIF de persona tal como puede quedar en un lexema, ya sin puntos
#: ni guiones: siete u ocho cifras, o una `X`, `Y`, `Z`, `K`, `L` o `M` y siete, con
#: una letra detrás o sin ella y un `_PREFIJO` delante si lo lleva (`1234567`,
#: `12345678`, `1234567L`, `X1234567`, `ES12345678`).
#:
#: Por qué una forma más, tras las de `dominio/nif.py` y `_CON_SEPARADORES`: aquellas
#: dicen qué es un NIF y qué se tapa al pintar, y esta dice qué lexema de la búsqueda
#: puede ser un trozo de uno. Es más ancha a propósito (sin letra de control, sin
#: dónde van los puntos) y no tapa ni enlaza nada: sólo `es_busqueda_de_persona` la usa.
_CUERPO = re.compile(
    rf"(?:{_PREFIJO})?(?:[XYZKLMxyzklm][0-9]{{7}}|[0-9]{{7,8}})[A-Za-z]?")


def _lleva_un_cuerpo(plegado: str) -> bool:
    """`True` si algún trozo de `plegado` (`_TROZO_DE_BUSQUEDA`) es, quitados sus
    puntos, un `_CUERPO`: el trozo entero si lleva alguna letra, o cualquiera de sus
    partes entre guiones.

    Por qué así (DEM-1, revisión del 2026-11-17, medido en `postgres:16`): el
    analizador parte por los guiones entre cifras y guarda cada parte con su guion
    delante (`2024-2025` da `2024` y `-2025`; `X-12.34567L`, `-12.34567`), pero une
    en un lexema los guiones de una palabra con letras (`x-1234567l`, `k1234-567l`), y deja los puntos
    dentro del lexema (`1.234.567`, `12.34567`). Por eso las cifras de un curso
    (`2024-2025`) no se suman entre sí y las de un NIE con puntos sí."""
    for m in _TROZO_DE_BUSQUEDA.finditer(plegado):
        trozo = m.group(0)
        partes = trozo.split("-")
        if any(c.isalpha() for c in trozo):
            partes.append(trozo.replace("-", ""))
        if any(_CUERPO.fullmatch(parte.replace(".", "")) for parte in partes):
            return True
    return False


def _pliegue(c: str) -> str:
    """`c` como lo lee la búsqueda al casar, por exceso: un carácter ASCII se queda;
    uno que sin sus tildes y en mayúsculas es un solo carácter ASCII pasa a serlo
    (`á` → `A`, `ı` → `I`, `ſ` → `S`, el signo del kelvin → `K`; sólo letras dan una
    letra o cifra); y cualquier otro es un espacio, un borde.

    Por qué (DEM-1, 2026-11-17): `normalizar_busqueda` (0018) y el analizador de
    PostgreSQL convierten dieciséis caracteres que no son ASCII en una letra ASCII
    (las vocales con tilde y diéresis, `ı`, `İ`, `ſ` y el signo del kelvin, medido en
    `postgres:16` y `postgres:16-alpine`), así que `12345678á` casa con `12345678A`.
    Plegar de más sólo hace rechazar de más. Lo que no se puede es unir dos trozos que
    la base separa, y la de Alpine separa en algunas letras modernas que la
    descomposición de compatibilidad daría por ASCII (`ꟲ`, U+A7F2, sería una `C`): por
    eso sólo vale la canónica (`NFD`), que deja como borde el ancho completo y las
    letras de modificador. `test_enlaces_busqueda.py` lo comprueba con cada carácter
    del plano básico contra la base de las pruebas."""
    if c.isascii():
        return c
    plegado = "".join(
        x for x in unicodedata.normalize("NFD", c) if not unicodedata.combining(x)).upper()
    return plegado if len(plegado) == 1 and plegado.isascii() else " "


#: Los dos caracteres que `normalizar_busqueda` (0018) cambia por uno que acaba en
#: ASCII: `Ã‰` pasa a `É` y luego a `E`, así que `K1234Ã‰67L` casa con `K1234E67L`.
#: Sus otros reemplazos (`&XD1`, `Ã‘`, `Ã¿`, `Ã?`, `Ð` y el `¿` entre letras) dan una
#: `Ñ`, que une lo que toca en un lexema que ningún NIF tiene, y `_pliegue` sólo
#: parte más que la base.
_REEMPLAZO_A_ASCII = ("Ã‰", "É")


def es_busqueda_de_persona(texto) -> bool:
    """`True` si `texto`, buscado en `buscar_*` (0018, 0024), podría casar con el NIF
    de una persona física que la página enseña tapado. Pura; no abre nada, así que
    contesta lo mismo, y en lo mismo, sea buena o mala la cifra. `None` es `False`.

    Lo es si, con `_REEMPLAZO_A_ASCII` hecho y cada carácter plegado como la
    búsqueda (`_pliegue`), `texto`
    entero es un NIF de persona para `/ficha` (`es_nif_de_persona`), si lleva algo que
    `enmascarar_personas` taparía (un DNI, un NIE o un `K`/`L`/`M` con su letra, con
    prefijo, separadores, en cualquier caja y entre otras palabras), o si lleva un
    trozo que, sin puntos ni guiones, sean siete u ocho cifras con una letra detrás o
    sin ella (`_lleva_un_cuerpo`).

    Por qué esas tres (DEM-1, el remedio provisional que el dueño eligió el
    2026-11-17): la búsqueda casa lexemas enteros de `to_tsvector`, ni prefijos ni
    subcadenas, así que sólo confirma un NIF quien escribe uno de sus lexemas. Un NIF
    pegado a su letra es un lexema (`12345678z`), que la máscara reconoce. Escrito con
    un guion, un punto o un espacio ante la letra, la base lo parte y guarda el cuerpo
    solo (`12345678`, `12.345.678`, el `1234567` de `X 1234567 L`); con un guion o un
    espacio tras la `X` de un NIE, guarda las siete cifras con la letra
    (`1234567l` de `X-1234567L`), y con puntos, las cifras con sus puntos
    (`1.234.567` de `X-1.234.567-L`). La máscara no reconoce esos lexemas y
    `_lleva_un_cuerpo` sí. Pegado a otra palabra (`MARCA12345678Z`) es otro lexema, y
    no hace falta rechazarlo.

    Lo que rechaza de más: los millones escritos con puntos (`1.500.000`), las
    fechas con puntos (`01.01.2025`) y un NIF de organización con un guion
    (`B-84840685`, cuyo lexema `-84840685` sería también el cuerpo de un DNI). Sin
    guion (`B84840685`), los nombres, los años, los cursos (`2024-2025`) y los códigos
    postales se buscan como siempre.

    Lo que deja pasar, a propósito, porque rechazarlo rompería búsquedas normales
    (DEM-3 en `pendientes.md`, que el dueño aceptó el 2026-11-17):
    un NIF escrito en grupos (`1234 5678Z`, `12 345 678Z`) da lexemas de dos a cuatro
    cifras (`1234`), y una letra suelta tras el cuerpo (`12345678 Q`) da un lexema de
    una letra, que dice la letra de control. Lo medido en 5433 está en PROGRESS §112."""
    texto = "" if texto is None else str(texto)
    plegado = "".join(_pliegue(c) for c in texto.replace(*_REEMPLAZO_A_ASCII))
    return (
        es_nif_de_persona(plegado)
        or enmascarar_personas(plegado) != plegado
        or _lleva_un_cuerpo(plegado)
    )


def _tapar_iban(m: re.Match[str]) -> str:
    """`[IBAN]` si lo que casó es un IBAN y, si no, lo que casó tal cual. Lo es si
    tras sus cuatro primeros caracteres sólo hay cifras (un IBAN español mal
    copiado se tapa igual) o, con letras ahí, si cuadra su dígito de control
    (ISO 13616: los cuatro primeros al final, cada letra su número, módulo 97).

    Por qué el control (revisión de 2026-11-03): sin él, una huella o un
    identificador en hexadecimal que empiece por dos letras y dos cifras
    (`af06b740fe82537a`) salía como IBAN. Uno de cada 97 cuadra por azar."""
    compacto = re.sub(r"[ -]", "", m.group(0)).upper()
    if compacto[4:].isdigit():
        return "[IBAN]"
    cifras = "".join(str(int(c, 36)) for c in compacto[4:] + compacto[:4])
    return "[IBAN]" if int(cifras) % 97 == 1 else m.group(0)


#: Lo que `enmascarar_para_el_registro` tapa antes que las personas, cada cosa con su
#: rótulo. El correo va primero, porque `612345678@gmail.com` empieza por un teléfono,
#: y las personas al final, porque `12345678z@gmail.com` empieza por un DNI: tapado
#: antes, el correo pierde su nombre y el dominio se queda.
#:
#: El correo pide un punto en el dominio (`a@b` y los `@@` y `@>` del SQL pasan) y
#: admite un apóstrofo entre letras de su nombre (`o'neil@x.es`), nunca delante: el de
#: un literal del SQL (`= 'ana@x.es'`) se queda. Su nombre empieza en un borde, para no
#: volver a leer una palabra larga desde cada letra. El IBAN son dos letras y dos cifras
#: con diez a treinta alfanuméricos pegados (con un espacio delante, si lo llevan; un
#: guion no, porque así acaba un UUID), o en grupos de cuatro en mayúsculas
#: separados por un espacio o un guion (en minúsculas, un grupo se comería la palabra
#: siguiente), y `_tapar_iban` decide si lo es. El teléfono es español: nueve cifras
#: que empiezan por 6, 7, 8 o 9, con `+34`, `0034` o `34` delante si los lleva, seguidas
#: o en los grupos de siempre: 3, 3 y 3 con espacios o guiones, y 3, 2, 2 y 2 o 2, 3, 2
#: y 2 también con puntos. Sólo esos grupos: con un separador cualquiera entre cifras,
#: un CPV con su dígito de control (`72000000-5`) salía como teléfono. Lo que va delante
#: sólo tiene que no ser una letra ni una cifra (`Tel.612345678`, el segundo de
#: `612345678,612345679`), y detrás no puede haber una o dos cifras tras un punto o una
#: coma (`612345678,50` es un importe).
#:
#: El residuo, a propósito: tres grupos de tres con puntos son un importe
#: (`612.345.678`), así que un teléfono escrito así no se tapa, ni uno pegado a una
#: letra. Tampoco un IBAN en grupos irregulares (`ES91 2100 0418 45 0200051332` deja
#: el final) ni un correo con espacios (`ana @ x.es`). Y al revés, salen tapados: un
#: importe de nueve cifras sin puntos que empiece por 6 a 9 (`importe > 600000000`,
#: también `600 000 000`), un identificador igual (`900000309`), la parte decimal de
#: nueve cifras de un número escrito en el texto (`0.612345678`) y un código de dos
#: letras, dos cifras y sólo cifras detrás (`CO2024000123456`). Es una línea de registro,
#: no la respuesta: perderlo cuesta poco.
#:
#: Se escapan también, sin haberlo decidido (probado el 2026-11-03): `(91) 234 56 78`,
#: `91 2345678`, un teléfono con el espacio duro U+00A0, `612/345/678`,
#: `ES91.2100.0418.4502.0005.1332`, `gb29 nwbk 6016 1331 9268 19` y `ana@localhost`. La
#: lista es sólo lo probado, y puede haber más.
_CONTACTOS: tuple[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]], ...] = (
    (re.compile(r"(?<![\w.+-])[\w.+-]+(?:'[\w.+-]+)*@[\w-]+(?:\.[\w-]+)+"), "[correo]"),
    (re.compile(
        r"(?<![0-9A-Za-z])[A-Za-z]{2}[0-9]{2}"
        r"(?: ?[0-9A-Za-z]{10,30}|(?:[ -][0-9A-Z]{4}){2,7}(?:[ -][0-9A-Z]{1,3})?)"
        r"(?![0-9A-Za-z])"), _tapar_iban),
    (re.compile(
        r"(?<![0-9A-Za-z])(?:(?:\+|00)?34[ -]?)?[6-9]"
        r"(?:[0-9]{8}|[0-9]{2}(?:[ -][0-9]{3}){2}|[0-9]{2}(?:[ .-][0-9]{2}){3}"
        r"|[0-9][ .-][0-9]{3}(?:[ .-][0-9]{2}){2})"
        r"(?![0-9A-Za-z])(?![.,][0-9]{1,2}(?![0-9]))"), "[teléfono]"),
)


def enmascarar_para_el_registro(texto) -> str:
    """`texto` con los correos, los IBAN y los teléfonos cambiados por su rótulo
    (`[correo]`, `[IBAN]`, `[teléfono]`) y después cada NIF de persona física
    como lo tapa `enmascarar_personas`. `None` es la cadena vacía. Pura.

    Por qué sólo en el registro (2026-11-03): la línea `chat.pregunta` guarda lo
    que el visitante tecleó y desde §87 puede viajar a CloudWatch; un visitante
    puede escribir ahí su correo o su teléfono. La pantalla no la usa: quien
    teclea ve lo que tecleó, y una fila con un importe de nueve cifras no debe
    salir como teléfono. La base tampoco: `demo_chat.enmascarar` es la gemela
    de `enmascarar_personas`. Los anuncios de BOE sí traen correos y teléfonos
    publicados (49 de los 51 XML de `tests/fixtures/boe` llevan `@`), y cuántos
    llegan a las vistas del chat está sin medir.

    Por qué un rótulo y no `MASCARA`: quien lee el registro distingue un correo
    tapado de un NIF tapado, y para estos datos no hay una máscara de la fuente
    que imitar."""
    texto = "" if texto is None else str(texto)
    for patron, reemplazo in _CONTACTOS:
        texto = patron.sub(reemplazo, texto)
    return enmascarar_personas(texto)


def para_el_chat(texto, *, sin_enlace: frozenset[str] = frozenset()) -> Markup:
    """Lo que pinta una celda o la explicación del chat: primero se
    enmascaran las personas físicas (DW-16) y después se enlazan los NIF, menos
    los de `sin_enlace` (DW-17)."""
    return enlazar(enmascarar_personas(texto), sin_enlace=sin_enlace)
