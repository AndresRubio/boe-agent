"""La forma de cada línea de un informe (diseño de la interfaz, 2026-10-07, §1–§2).

Capa `web/`, pura: ni E/S, ni Jinja, ni enlaces. `formar(lineas)` lee en orden
las líneas que imprime un comando y las devuelve en bloques (`Bloque`), cada
uno con sus líneas (`Linea`) y cada línea con sus partes (`Parte`).

Invariantes, que comprueba `tests/web/test_forma.py`:
- **Ninguna línea se pierde ni cambia.** `todas_las_lineas(formar(x))` es
  `x` partido por `"\\n"`, en el mismo orden; la forma `texto` casa con
  cualquier línea, así que una línea que ninguna regla reconoce sale tal
  cual.
- **Las partes de una línea, unidas, son la línea.** Cada parte es un trozo
  exacto del texto; nada se añade, se quita ni se reformatea (las cifras
  salen como las imprime el comando).
- **Ninguna parte parte un NIF.** Sólo se corta por los separadores de
  campos de los comandos (` · `, `: `, dos espacios, `/` y ` = ` de una
  medida, los corchetes de su población), nunca dentro de un token: los
  enlaces de `enlaces.enlazar` se aplican parte a parte.

Por qué un módulo aparte y puro: la regla §4.1 de la demo dice que cada
página pinta las líneas de su comando; si la forma se decidiera en la
plantilla, un cambio de dibujo podría tocar el texto sin que ninguna prueba
lo viera. Aquí la forma es un dato, y la prueba de la unión lo vigila.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from boe_agent.comandos.retrasos import ETIQUETA_RECORTE


@dataclass(frozen=True)
class Parte:
    """Un trozo exacto de una línea y su papel en el dibujo.

    Papeles: `sep` (un separador que el dibujo no muestra pero el texto
    conserva: `·`, `=`, `: `, los corchetes, el `#`), `sangria`, `etiqueta`,
    `libro`, `fraccion`, `pct`, `poblacion`, `titulo`, `detalle`, `celda`,
    `columna`, `nota`, `cuenta`, `clave`, `nombre`, `dato`, `consulta`,
    `contador`, `texto`."""

    texto: str
    papel: str


@dataclass(frozen=True)
class Linea:
    """Una línea impresa, exacta, con sus partes y su nivel de sangría.

    `nivel` cuenta la sangría en pasos de tres espacios hacia arriba: 3
    espacios son 1, 6 son 2, 9 son 3; las filas de `buscar`, con dos, son 1."""

    texto: str
    partes: tuple[Parte, ...]
    nivel: int


def _vacio() -> Mapping:
    return MappingProxyType({})


@dataclass(frozen=True)
class Bloque:
    """Un bloque de líneas con una misma forma.

    `extra` lleva lo propio de cada forma, sacado siempre del texto de sus
    líneas: `medida` → `pct`, `sentido`, `libro`; `tabla` → `cabecera`,
    `filas`, `leyenda`, `pie` (más `vacia`); `grupo` → `vacio`; las demás,
    nada. Es de sólo lectura y no entra en la igualdad ni en el hash: deriva
    de `lineas`, que sí entran."""

    tipo: str
    lineas: tuple[Linea, ...]
    extra: Mapping = field(default_factory=_vacio, compare=False)


#: Las etiquetas de medida en las que un porcentaje alto es lo bueno.
#:
#: Por qué: en las filas de periodo (`ventanas del mes barridas`,
#: `completitud del sumario`) el 100 % es haberlo mirado todo, y un 40 % es el
#: problema; en el resto de medidas de cobertura y en las compañeras la cifra
#: cuenta filas con un defecto (sin clave, en cuarentena, sin ruta…), y lo
#: bueno es que sea baja. El color de la barra se invierte con esto (diseño §2).
ETIQUETAS_ALTO_ES_BUENO = ("ventanas del mes barridas", "completitud del sumario")

#: Las etiquetas de medida que no son ni buenas ni malas, y cuya barra no lleva color de alarma.
#: Por qué:
#: - `descartes de L0`: descartar casi todo lo que manda BDNS es la ingesta normal (la API da más
#:   que la ventana), no un defecto.
#: - `dinero en lotes compartidos` y `lote con varios adjudicatarios`: dicen cómo están hechos los
#:   lotes del BOE (un acuerdo marco adjudica un lote a varias empresas), no que falte o falle un
#:   dato. Un 35 % de dinero en lotes compartidos no es un 35 % de algo mal cargado.
#: - `concesiones en las 20 filas` (A6, `retrasos`): cuánto del mes enseña la tabla por
#:   convocante cuando se corta, no un defecto.
#: - `marca PYME` (A3b, `adjudicatario sin marca PYME` y la línea de la ficha): el BOE no
#:   publica un "no", así que en una adjudicación sin la marca el anuncio no lo dice de ese
#:   adjudicatario, y no es un dato que falte. Un 46 % en rojo se leería como un 46 % mal cargado (diseño A2b+A3b DAb-2).
ETIQUETAS_NEUTRAS = ("descartes de L0", "dinero en lotes compartidos", "lote con varios adjudicatarios",
                     ETIQUETA_RECORTE, "marca PYME")

#: Los libros que encabezan una etiqueta de `v_cobertura` (`libro/figura…`).
LIBROS = ("concesiones", "contratos")

_SEP_TABLA = " · "
_SEP_LISTA = "  "

_MEDIDA = re.compile(
    r"^(?P<sangria> *)(?P<etiqueta>[^ ].*?): "
    r"(?P<num>[^ ]+)/(?P<den>[^ ]+) = "
    r"(?P<pct>[0-9]+(?:\.[0-9]+)?%|sin denominador|sin clave)"
    r"(?:(?P<abre>  \[)(?P<poblacion>.*)(?P<cierra>\]))?$"
)
_LEYENDA = re.compile(r"^(?P<sangria> {3,})(?P<titulo>[^ ].*?)(?P<cuenta> \([0-9]+ filas\))$")
_PIE = re.compile(r"^(?P<sangria> {3,})(?P<nota>… y [0-9]+ (?:filas )?más)$")
_SIN_FILAS = re.compile(r"^(?P<sangria> *)(?P<nota>\(sin filas\))$")
#: Una columna de cabecera: un nombre de columna, o el par `etiqueta =
#: numerador/denominador` con que `metricas` nombra una cuota.
_COLUMNA = re.compile(r"^[a-z0-9_]+(?: = [a-z0-9_]+/[a-z0-9_]+)?$")
#: Un grupo: `nombre:`, `nombre [libro]:`, `nombre: (ninguna)`, y con una
#: aclaración entre paréntesis tras el libro (`compañeras [libro] (de todo lo
#: cargado, no sólo del periodo):`, A8), que es su nota.
_GRUPO = re.compile(
    r"^(?P<nombre>[^ :][^:]*?)(?P<libro> \[[^\]]+\])?(?P<aclaracion> \([^()]*\))?(?P<dos>:)"
    r"(?P<ninguna> \(ninguna\))?$"
)
_LISTA = re.compile(r"^  [^ ]")
_RESUMEN = re.compile(
    r'^(?P<consulta>".*")(?P<dos>: )(?P<cuentas>[0-9]+ [^ ·]+(?: · [0-9]+ [^ ·]+)*)$'
)
_AVISO = re.compile(r"^(?P<marca>AVISO: )(?P<resto>.*)$")
_FILA = re.compile(r"^(?P<mes>[0-9]{4}-[0-9]{2})(?P<dos>: )(?P<resto>.*· p50 .*)$")


def _sangria(texto: str) -> int:
    return len(texto) - len(texto.lstrip(" "))


def _nivel(texto: str) -> int:
    """La sangría en pasos de tres espacios, redondeada hacia arriba: las
    filas de `buscar` llevan dos espacios y están un nivel por debajo de su
    cabecera, como las de tres."""
    return -(-_sangria(texto) // 3)


def _linea(texto: str, partes: list[Parte]) -> Linea:
    """Una `Linea` sin partes vacías.

    Por qué no comprueba aquí que las partes unidas sean `texto`: lo vigila
    la prueba de la unión sobre las líneas de todas las páginas, y un
    arreglo silencioso aquí (volver a una sola parte) le escondería el
    fallo."""
    return Linea(texto=texto, partes=tuple(p for p in partes if p.texto), nivel=_nivel(texto))


def _con_sangria(texto: str) -> tuple[list[Parte], str]:
    n = _sangria(texto)
    return [Parte(texto[:n], "sangria")], texto[n:]


def _cortar(texto: str, sep: str, papel: str) -> list[Parte]:
    """`texto` en trozos de `papel` separados por partes `sep`."""
    partes: list[Parte] = []
    for i, trozo in enumerate(texto.split(sep)):
        if i:
            partes.append(Parte(sep, "sep"))
        partes.append(Parte(trozo, papel))
    return partes


def _celdas(texto: str, papel: str) -> list[Parte]:
    """Una línea de tabla: su sangría y sus celdas, con los ` · ` como `sep`.
    Una celda de métricas como `top1 = 28223.34/28223.34 = 100.000%` no tiene
    ` · ` dentro y sale entera."""
    partes, resto = _con_sangria(texto)
    return partes + _cortar(resto, _SEP_TABLA, papel)


def _es_cabecera(texto: str) -> bool:
    celdas = texto.strip(" ").split(_SEP_TABLA)
    return len(celdas) >= 2 and all(_COLUMNA.match(c) for c in celdas)


def _es_linea_de_tabla(texto: str) -> bool:
    """Tres espacios de sangría o más y algún ` · `. Con dos es una fila de
    `buscar`, aunque su nombre lleve un ` · `."""
    return _sangria(texto) >= 3 and _SEP_TABLA in texto


def _empieza_por_etiqueta(texto: str) -> bool:
    """La línea dice `etiqueta: …` antes de su primer ` · `: es una frase con
    cifras (la horquilla de la ruta, su error medido), no una fila de tabla.

    Por qué basta: ninguna fila de tabla sin cabecera (las candidatas de la
    ficha) lleva `: ` antes de su primera celda, porque empiezan por la clave
    (`nif:Q…`, sin espacio tras los dos puntos); y una fila dentro de una
    tabla ya abierta no pasa por aquí."""
    resto = texto.lstrip(" ")
    dos = resto.find(": ")
    return dos != -1 and dos < resto.find(_SEP_TABLA)


# --- las partes de cada forma ------------------------------------------------


def _partes_titulo(texto: str) -> list[Parte]:
    """`# clave  nombre  · tipo t`: la marca, y los campos separados por dos
    espacios (clave, nombre, el resto como detalle)."""
    partes = [Parte("# ", "sep")]
    papeles = ("clave", "nombre")
    for i, trozo in enumerate(texto[2:].split(_SEP_LISTA)):
        if i:
            partes.append(Parte(_SEP_LISTA, "sep"))
        partes.append(Parte(trozo, papeles[i] if i < len(papeles) else "detalle"))
    return partes


def _partes_seccion(texto: str) -> list[Parte]:
    """`## nombre: resto` → título y detalle; sin `: `, el primer token es el
    título (`## v_metrica_x [libro] (N filas)`, `## cobertura`). Las cifras
    del detalle siguen siendo texto: es la cabecera de una tarjeta."""
    cuerpo = texto[3:]
    partes = [Parte("## ", "sep")]
    if ": " in cuerpo:
        titulo, detalle = cuerpo.split(": ", 1)
        return partes + [Parte(titulo, "titulo"), Parte(": ", "sep"), Parte(detalle, "detalle")]
    titulo, espacio, detalle = cuerpo.partition(" ")
    return partes + [Parte(titulo, "titulo"), Parte(espacio + detalle, "detalle")]


def _medida(texto: str) -> tuple[list[Parte], dict] | None:
    m = _MEDIDA.match(texto)
    if m is None or _SEP_TABLA in m["etiqueta"]:
        return None
    etiqueta = m["etiqueta"]
    libro, _, figura = etiqueta.partition("/")
    libro = libro if figura and libro in LIBROS else None
    partes = [Parte(m["sangria"], "sangria")]
    if libro is not None:
        partes += [Parte(libro + "/", "libro"), Parte(figura, "etiqueta")]
    else:
        partes.append(Parte(etiqueta, "etiqueta"))
    partes += [
        Parte(": ", "sep"),
        Parte(f"{m['num']}/{m['den']}", "fraccion"),
        Parte(" = ", "sep"),
        Parte(m["pct"], "pct"),
    ]
    if m["abre"] is not None:
        partes += [Parte(m["abre"], "sep"), Parte(m["poblacion"], "poblacion"),
                   Parte(m["cierra"], "sep")]
    pct = float(m["pct"][:-1]) if m["pct"].endswith("%") else None
    if any(e in etiqueta for e in ETIQUETAS_NEUTRAS):
        sentido = "neutro"
    elif any(e in etiqueta for e in ETIQUETAS_ALTO_ES_BUENO):
        sentido = "alto_es_bueno"
    else:
        sentido = "bajo_es_bueno"
    extra = {"pct": pct, "sentido": sentido,
             "libro": libro}
    return partes, extra


def _partes_grupo(m: re.Match) -> list[Parte]:
    partes = [Parte(m["nombre"], "titulo")]
    if m["libro"]:
        partes += [Parte(" [", "sep"), Parte(m["libro"][2:-1], "libro"), Parte("]", "sep")]
    if m["aclaracion"]:
        partes += [Parte(" ", "sep"), Parte(m["aclaracion"][1:], "nota")]
    partes.append(Parte(m["dos"], "sep"))
    if m["ninguna"]:
        partes += [Parte(" ", "sep"), Parte(m["ninguna"][1:], "nota")]
    return partes


def _partes_lista(texto: str) -> list[Parte]:
    """`  clave  nombre  …  (n)`: los campos van separados por dos espacios;
    el primero es la clave (o `—`), el segundo el nombre, el `(n)` final la
    cuenta y `sin ficha: …` la nota de una fila sin NIF completo."""
    partes, resto = _con_sangria(texto)
    trozos = resto.split(_SEP_LISTA)
    for i, trozo in enumerate(trozos):
        if i:
            partes.append(Parte(_SEP_LISTA, "sep"))
        if i == 0:
            papel = "clave"
        elif i == len(trozos) - 1 and trozo.startswith("(") and trozo.endswith(")"):
            papel = "cuenta"
        elif trozo.startswith("sin ficha:"):
            papel = "nota"
        elif i == 1:
            papel = "nombre"
        else:
            papel = "dato"
        partes.append(Parte(trozo, papel))
    return partes


def _partes_resumen(m: re.Match) -> list[Parte]:
    return [Parte(m["consulta"], "consulta"), Parte(m["dos"], "sep"),
            *_cortar(m["cuentas"], _SEP_TABLA, "contador")]


def _partes_fila(m: re.Match) -> list[Parte]:
    return [Parte(m["mes"], "etiqueta"), Parte(m["dos"], "sep"),
            *_cortar(m["resto"], _SEP_TABLA, "dato")]


def _partes_texto(texto: str) -> list[Parte]:
    partes, resto = _con_sangria(texto)
    return partes + [Parte(resto, "texto")]


# --- el recorrido -------------------------------------------------------------


class _Tabla:
    """Una tabla que se está leyendo: su leyenda, su cabecera, sus filas y
    su pie, en el orden en que llegan."""

    def __init__(self, nivel: int):
        self.nivel = nivel
        self.lineas: list[Linea] = []
        self.leyenda: Linea | None = None
        self.cabecera: Linea | None = None
        self.filas: list[Linea] = []
        self.pie: Linea | None = None

    def bloque(self, vacia: bool = False) -> Bloque:
        return Bloque("tabla", tuple(self.lineas), MappingProxyType({
            "cabecera": self.cabecera, "filas": tuple(self.filas),
            "leyenda": self.leyenda, "pie": self.pie,
            "vacia": vacia or (not self.filas),
        }))


def partir(lineas: Iterable[str]) -> list[str]:
    """Cada elemento partido por `"\\n"`: un aviso de varias líneas es un
    solo elemento (un solo `print`) y sale como varias líneas."""
    return [trozo for linea in lineas for trozo in linea.split("\n")]


def formar(lineas: Iterable[str]) -> list[Bloque]:
    """Los bloques de `lineas`, en orden. Cada línea entra en exactamente un
    bloque, tal cual. Las reglas, en este orden (la primera que casa gana):

    1. en blanco → `vacio` (cierra la tabla, la lista o el aviso abiertos);
    2. `# …` → `titulo`;
    3. `## …` → `seccion` (la primera línea de tabla tras ella es su cabecera);
    4. `[sangría]etiqueta: n/d = p%  [población]`, también `= sin
       denominador` y `-/d = sin clave` → `medida`;
    5. tabla: `(sin filas)` → tabla vacía; `   título (N filas)` → leyenda
       que abre una tabla; `   … y N [filas] más` → pie de la tabla abierta;
       una línea con ` · ` y sangría → fila de la tabla abierta, o su
       cabecera si sus celdas son nombres de columna y se espera una, o la
       primera fila de una tabla sin cabecera si no empieza por `etiqueta: `;
    6. `grupo:`, `grupo: (ninguna)`, `grupo [libro]:`, `grupo [libro]
       (aclaración):` sin sangría → `grupo`;
    7. dos espacios de sangría → fila de `lista` (las seguidas, un bloque);
    8. `"q": N a · N b · …` → `resumen`;
    9. `AVISO: …` → `aviso`, con las líneas sin sangría que le siguen y que
       ninguna regla anterior reconoce;
    10. `aaaa-mm: … · p50 … · …` → `fila`;
    11. lo demás → `texto`, con su nivel.

    Pura: no lee ni escribe nada fuera de sus argumentos."""
    bloques: list[Bloque] = []
    tabla: _Tabla | None = None
    lista: list[Linea] | None = None
    aviso: list[Linea] | None = None
    espera_cabecera = False

    def cerrar() -> None:
        nonlocal tabla, lista, aviso
        if tabla is not None:
            bloques.append(tabla.bloque())
        if lista is not None:
            bloques.append(Bloque("lista", tuple(lista)))
        if aviso is not None:
            bloques.append(Bloque("aviso", tuple(aviso)))
        tabla = lista = aviso = None

    def solo(tipo: str, linea: Linea, extra: dict | None = None) -> None:
        cerrar()
        bloques.append(Bloque(tipo, (linea,), MappingProxyType(extra or {})))

    for texto in partir(lineas):
        if not texto.strip(" "):
            solo("vacio", _linea(texto, _con_sangria(texto)[0]))
            espera_cabecera = False
            continue
        if texto.startswith("# "):
            solo("titulo", _linea(texto, _partes_titulo(texto)))
            espera_cabecera = False
            continue
        if texto.startswith("## "):
            solo("seccion", _linea(texto, _partes_seccion(texto)))
            espera_cabecera = True
            continue
        medida = _medida(texto)
        if medida is not None:
            solo("medida", _linea(texto, medida[0]), medida[1])
            espera_cabecera = False
            continue

        # 5. tablas
        m = _SIN_FILAS.match(texto)
        if m is not None:
            cerrar()
            vacia = _Tabla(_nivel(texto))
            vacia.lineas.append(_linea(texto, [Parte(m["sangria"], "sangria"),
                                               Parte(m["nota"], "nota")]))
            bloques.append(vacia.bloque(vacia=True))
            espera_cabecera = False
            continue
        m = _LEYENDA.match(texto)
        if m is not None and _SEP_TABLA not in texto:
            cerrar()
            tabla = _Tabla(_nivel(texto))
            tabla.leyenda = _linea(texto, [Parte(m["sangria"], "sangria"),
                                           Parte(m["titulo"], "titulo"),
                                           Parte(m["cuenta"], "cuenta")])
            tabla.lineas.append(tabla.leyenda)
            espera_cabecera = True
            continue
        m = _PIE.match(texto)
        if m is not None and tabla is not None and tabla.pie is None:
            tabla.pie = _linea(texto, [Parte(m["sangria"], "sangria"), Parte(m["nota"], "nota")])
            tabla.lineas.append(tabla.pie)
            cerrar()
            espera_cabecera = False
            continue
        if _es_linea_de_tabla(texto):
            abierta = tabla is not None and tabla.nivel == _nivel(texto) and tabla.pie is None
            vacia_aun = abierta and tabla is not None and tabla.cabecera is None and not tabla.filas
            if (vacia_aun or (not abierta and espera_cabecera)) and _es_cabecera(texto):
                if not abierta:
                    cerrar()
                    tabla = _Tabla(_nivel(texto))
                assert tabla is not None  # `abierta` exige una tabla, y si no lo estaba se acaba de abrir
                tabla.cabecera = _linea(texto, _celdas(texto, "columna"))
                tabla.lineas.append(tabla.cabecera)
                espera_cabecera = False
                continue
            if abierta:
                assert tabla is not None  # `abierta` exige una tabla
                fila = _linea(texto, _celdas(texto, "celda"))
                tabla.filas.append(fila)
                tabla.lineas.append(fila)
                espera_cabecera = False
                continue
            if not _empieza_por_etiqueta(texto):
                cerrar()
                tabla = _Tabla(_nivel(texto))
                fila = _linea(texto, _celdas(texto, "celda"))
                tabla.filas.append(fila)
                tabla.lineas.append(fila)
                espera_cabecera = False
                continue

        m = _GRUPO.match(texto)
        if m is not None:
            solo("grupo", _linea(texto, _partes_grupo(m)), {"vacio": m["ninguna"] is not None})
            espera_cabecera = False
            continue
        if _LISTA.match(texto):
            if lista is None:
                cerrar()
                lista = []
            lista.append(_linea(texto, _partes_lista(texto)))
            espera_cabecera = False
            continue
        m = _RESUMEN.match(texto)
        if m is not None:
            solo("resumen", _linea(texto, _partes_resumen(m)))
            espera_cabecera = False
            continue
        m = _AVISO.match(texto)
        if m is not None:
            # El aviso no cambia `espera_cabecera`: en métricas va entre la
            # sección de `v_metrica_composicion` y la cabecera de su tabla.
            cerrar()
            aviso = [_linea(texto, [Parte(m["marca"], "etiqueta"), Parte(m["resto"], "texto")])]
            continue
        m = _FILA.match(texto)
        if m is not None:
            solo("fila", _linea(texto, _partes_fila(m)))
            espera_cabecera = False
            continue
        if aviso is not None and _nivel(texto) == 0:
            aviso.append(_linea(texto, _partes_texto(texto)))
            continue
        solo("texto", _linea(texto, _partes_texto(texto)))
        espera_cabecera = False

    cerrar()
    return bloques


def todas_las_lineas(bloques: Iterable[Bloque]) -> list[str]:
    """El texto de cada línea de `bloques`, en orden: la invariante es que
    sea la entrada de `formar`, partida."""
    return [linea.texto for bloque in bloques for linea in bloque.lineas]


def libro_de(bloque: Bloque) -> str | None:
    """`concesiones` o `contratos` si la primera línea del bloque empieza por
    `libro/` (las filas de `v_cobertura`), y si no `None`.

    Por qué mira el texto y no sólo `extra["libro"]`: una fila de cobertura
    que no casara con la forma de medida saldría como `texto`, y aun así su
    tarjeta es la de su libro."""
    if bloque.tipo == "medida":
        return bloque.extra.get("libro")
    if not bloque.lineas:
        return None
    primera = bloque.lineas[0].texto
    libro, barra, _ = primera.partition("/")
    return libro if barra and libro in LIBROS else None
