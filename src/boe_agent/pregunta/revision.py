"""La revisión del SQL del modelo antes de correrlo (C12, diseño
2026-10-18-unidad-c12-revision-del-sql §3 y §4).

Capa `pregunta/`, pura. Cuatro errores que el modelo comete aunque el prompt los
prohíbe, leídos del texto con expresiones regulares sobre una copia enmascarada
(sin analizador de SQL: `sqlglot` no es dependencia):

- un `GROUP BY` por posición que apunta a un agregado, que Postgres rechaza: si
  todo el `GROUP BY` es por posición y todo el `SELECT` son agregados, se quita;
  si no, se devuelve;
- `sum(importe_lote)` sin `representa_al_lote` en ninguna parte: se devuelve;
- un nombre comparado tal cual, con `=` o `LIKE` y un literal: se devuelve, un
  mensaje por forma de búsqueda (nivel2 y nivel3 juntas, uno);
- un `UNION` en una consulta que lee los dos libros (`junta_libros`): se devuelve.
  Apila cifras de concesiones y de contratos bajo una cabecera, el paso antes de
  sumarlas, y una suma sobre la unión las suma (p10, 2026-10-25).

Invariantes:
- Sólo pide lo que el prompt ya pide (diseño §3, 1): ninguna consulta de
  referencia ni ningún ejemplo del prompt dispara nada, y `ILIKE` sobre un
  nombre pasa (la referencia de p23 lo usa). El `UNION` de los dos libros lo
  prohíbe la regla de los dos libros, que no se suman: el prompt no lo nombra, y
  nombrarlo movería la huella.
- La máscara tiene el largo del original: una posición en ella es la misma en
  el texto, y la única reescritura corta el texto original.
- Lo que no entiende lo deja pasar: el error que quede lo dirá Postgres.
"""

import re
from dataclasses import dataclass

from boe_agent.pregunta import libros
from boe_agent.pregunta.instrucciones import COMO_SE_BUSCA, SUMA_DE_LOTES

QUITADO = "group by quitado"
AGRUPA_AGREGADO = "group by sobre un agregado"
LOTE = "importe_lote sin representa_al_lote"
NOMBRE = "nombre comparado tal cual"
LIBROS_EN_UNA_COLUMNA = "dos libros en una columna"

#: Lo que vuelve al modelo con un `UNION` de los dos libros. Corto: con el mensaje de un
#: nombre de adjudicatario tiene que caber en `instrucciones.LARGO_MAXIMO_ERROR`.
MENSAJE_LIBROS_EN_UNA_COLUMNA = (
    "UNION apila cifras de concesiones y de contratos en una columna, y los dos libros nunca"
    " se suman: da cada libro en su columna, con dos subconsultas y CROSS JOIN")

#: Las columnas con nombres de personas u organizaciones que el chat ve, y la forma de
#: buscar cada una (`instrucciones.COMO_SE_BUSCA`). `nivel1` no está: es una lista cerrada.
COLUMNAS_DE_NOMBRE = {
    "adjudicatario_raw": "adjudicatario",
    "nombre_preferido": "beneficiario",
    "nombre_raw": "beneficiario",
    "beneficiario_raw": "beneficiario",
    "nivel2": "convocante",
    "nivel3": "convocante",
    "nivel2_raw": "convocante",
    "nivel3_raw": "convocante",
    "organo_raw": "organo",
    "departamento_raw": "organo",
}

_AGREGADOS = (
    "count", "sum", "avg", "min", "max", "array_agg", "string_agg", "bool_and", "bool_or",
    "every", "json_agg", "jsonb_agg", "json_object_agg", "jsonb_object_agg", "stddev",
    "stddev_pop", "stddev_samp", "variance", "var_pop", "var_samp", "percentile_cont",
    "percentile_disc", "mode",
)
_LLAMADA_AGREGADA = re.compile(rf"\b(?:{'|'.join(_AGREGADOS)})\s*\(", re.I)
_SUBCONSULTA_O_VENTANA = re.compile(r"\b(?:select|over)\b", re.I)

#: Lo que no es SQL: una cadena E'…' (con `\'` dentro), una entre dólares (`$$…$$`,
#: `$q$…$q$`), un literal, un identificador entre comillas y un comentario.
_MASCARA = re.compile(
    r"(?<![\w$])[eE]'(?:[^'\\]|\\.|'')*'|\$((?:[^\W\d]\w*)?)\$.*?\$\1\$"
    r"|'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|--[^\n]*|/\*.*?\*/", re.S)
_SELECT = re.compile(r"\bselect\b", re.I)
_SELECT_CABEZA = re.compile(r"\s*(?:distinct\s+on\s*\(|distinct\b|all\b)?", re.I)
_FROM = re.compile(r"\bfrom\b", re.I)
_GROUP_BY = re.compile(r"\s*\bgroup\s+by\b", re.I)
#: Lo que acaba la lista de un GROUP BY en su nivel de paréntesis.
_FIN_DE_GROUP_BY = re.compile(
    r"\b(?:having|order|limit|offset|fetch|window|union|intersect|except)\b", re.I)
_NUMERO = re.compile(r"\s*(\d+)\s*")
_SUMA_DE_LOTE = re.compile(r"\bsum\s*\(\s*(?:distinct\s+)?(?:\w+\.)?importe_lote\s*\)", re.I)
_COLUMNA_DE_NOMBRE = re.compile(
    rf"(?<![\w.\"])(?:\w+\.)?({'|'.join(COLUMNAS_DE_NOMBRE)})\b", re.I)
_COMPARACION_CON_LITERAL = re.compile(r"\s*(=|like\b)\s*'", re.I)
_ENVOLTORIO = re.compile(r"\b(?:lower|upper|unaccent|trim|btrim)\s*\(\s*\Z", re.I)
_CIERRE = re.compile(r"\s*\)")
#: Sólo `UNION` apila filas de las dos ramas: `INTERSECT` y `EXCEPT` dan valores de un lado.
_UNION = re.compile(r"\bunion\b", re.I)


@dataclass(frozen=True)
class Revision:
    """`sql` es lo que corre (reescrito, si se quitó un GROUP BY); `disparadas`,
    qué comprobaciones saltaron, cada una una vez y en su orden; `problemas`,
    lo que se devuelve al modelo, un mensaje por problema."""
    sql: str
    disparadas: tuple[str, ...] = ()
    problemas: tuple[str, ...] = ()


def _enmascarar(sql: str) -> str:
    """`sql` con el interior de cada literal y de cada identificador entre comillas
    rellenado, y cada comentario en blanco, al mismo largo."""
    def tapar(m: re.Match) -> str:
        texto = m.group(0)
        if texto.startswith(("--", "/*")):
            return re.sub(r"[^\n]", " ", texto)
        return texto[0] + "_" * (len(texto) - 2) + texto[-1]
    return _MASCARA.sub(tapar, sql)


def _profundidades(mascara: str) -> list[int]:
    """La profundidad de paréntesis y corchetes antes de cada carácter: la coma de
    `ARRAY[1, 2]` no separa la lista del SELECT."""
    salida, nivel = [], 0
    for c in mascara:
        if c in ")]":
            nivel -= 1
        salida.append(nivel)
        if c in "([":
            nivel += 1
    return salida


def _partir(mascara: str, inicio: int, fin: int, prof: list[int], nivel: int) -> list[str]:
    """`mascara[inicio:fin]` partida por las comas de `nivel`."""
    trozos, desde = [], inicio
    for i in range(inicio, fin):
        if mascara[i] == "," and prof[i] == nivel:
            trozos.append(mascara[desde:i])
            desde = i + 1
    trozos.append(mascara[desde:fin])
    return trozos


def _primero_en_nivel(patron: re.Pattern, mascara: str, desde: int, hasta: int,
                      prof: list[int], nivel: int) -> int | None:
    for m in patron.finditer(mascara, desde, hasta):
        if prof[m.start()] == nivel:
            return m.start()
    return None


def _es_agregado(item: str) -> bool:
    return bool(_LLAMADA_AGREGADA.search(item)) and not _SUBCONSULTA_O_VENTANA.search(item)


def _group_by(mascara: str, prof: list[int]) -> tuple[list[tuple[int, int]], list[str]]:
    """Los tramos `(inicio, fin)` de cada GROUP BY que se puede quitar, y un mensaje
    por cada uno que apunta a un agregado y no se puede quitar."""
    quitar, problemas = [], []
    for g in _GROUP_BY.finditer(mascara):
        nivel = prof[g.end() - 1]
        # El SELECT de este GROUP BY: el último antes, al mismo nivel, sin salir de él.
        inicio_select = None
        for s in _SELECT.finditer(mascara, 0, g.start()):
            if prof[s.start()] == nivel and min(prof[s.start():g.start()] or [nivel]) >= nivel:
                inicio_select = s.end()
        if inicio_select is None:
            continue
        cabeza = _SELECT_CABEZA.match(mascara, inicio_select)
        inicio_lista = inicio_select if cabeza is None else cabeza.end()
        fin_lista = _primero_en_nivel(_FROM, mascara, inicio_lista, g.start(), prof, nivel)
        items = _partir(mascara, inicio_lista, g.start() if fin_lista is None else fin_lista,
                        prof, nivel)
        # La lista del GROUP BY: hasta su fin en este nivel, o hasta salir de él.
        fin = next((i for i in range(g.end(), len(mascara)) if prof[i] < nivel), len(mascara))
        corte = _primero_en_nivel(_FIN_DE_GROUP_BY, mascara, g.end(), fin, prof, nivel)
        fin = fin if corte is None else corte
        claves = _partir(mascara, g.end(), fin, prof, nivel)
        posiciones = [int(m.group(1)) for c in claves if (m := _NUMERO.fullmatch(c))]
        a_un_agregado = [n for n in posiciones if 1 <= n <= len(items) and _es_agregado(items[n - 1])]
        if not a_un_agregado:
            continue
        if len(posiciones) == len(claves) and all(_es_agregado(i) for i in items):
            # Desde el espacio que precede a GROUP BY hasta el último número: lo que sigue
            # (` ORDER BY`, `)`) queda con su espacio.
            quitar.append((g.start(), g.end() + len(mascara[g.end():fin].rstrip())))
        else:
            problemas.append(
                f"GROUP BY {a_un_agregado[0]} apunta a un agregado de la lista del SELECT, y"
                " Postgres no agrupa por un agregado: agrupa sólo por las columnas que no lo son")
    return quitar, problemas


def _nombres(mascara: str) -> list[str]:
    """Un mensaje por cada forma de búsqueda con alguna columna comparada con `=` o
    `LIKE` y un literal. Las columnas de una misma forma van juntas: repetir la forma
    llevaba el mensaje más allá de `instrucciones.LARGO_MAXIMO_ERROR`, y el reintento
    lo cortaba."""
    vistas: dict[str, str] = {}
    for m in _COLUMNA_DE_NOMBRE.finditer(mascara):
        despues = m.end()
        # `lower(nombre) LIKE '…'` sigue siendo el nombre tal cual;
        # `normalizar_busqueda(nombre) LIKE …` es la forma del prompt.
        cerrada = _CIERRE.match(mascara, despues)
        if cerrada is not None and _ENVOLTORIO.search(mascara, 0, m.start()):
            despues = cerrada.end()
        comparacion = _COMPARACION_CON_LITERAL.match(mascara, despues)
        if comparacion is not None:
            vistas.setdefault(m.group(1).lower(), comparacion.group(1).upper())
    por_forma: dict[str, dict[str, str]] = {}
    for columna, op in vistas.items():
        por_forma.setdefault(COLUMNAS_DE_NOMBRE[columna], {})[columna] = op
    mensajes = []
    for forma, columnas in por_forma.items():
        *antes, ultima = columnas
        sujeto = f"{', '.join(antes)} y {ultima} se comparan" if antes else f"{ultima} se compara"
        ops = " y ".join(dict.fromkeys(columnas.values()))
        mensajes.append(f"{sujeto} tal cual con {ops}, y una fuente escribe un nombre de muchas"
                        f" formas: {COMO_SE_BUSCA[forma]}")
    return mensajes


def junta_libros(sql: str) -> bool:
    """`True` si `sql` tiene un `UNION` fuera de literales, identificadores entre comillas
    y comentarios, y nombra relaciones de los dos libros (`libros.por_nombres`).

    Por qué todo el texto y no rama por rama: una CTE o una subconsulta llevan un libro a
    una rama con otro nombre, y el texto entero las nombra. El error va hacia avisar de
    más: un `UNION` dentro de un libro en una consulta que lee también el otro, o dos ramas
    de `v_metrica_composicion` filtradas por el mismo libro, también cuentan."""
    return (bool(_UNION.search(_enmascarar(sql)))
            and libros.por_nombres(sql) == {libros.CONCESIONES, libros.CONTRATOS})


def revisar(sql: str) -> Revision:
    """La revisión de `sql`, ya pasado por `guarda.comprobar`."""
    mascara = _enmascarar(sql)
    prof = _profundidades(mascara)
    disparadas: list[str] = []
    problemas: list[str] = []
    quitar, agrupa = _group_by(mascara, prof)
    if quitar:
        disparadas.append(QUITADO)
        for inicio, fin in reversed(quitar):
            sql = sql[:inicio] + sql[fin:]
            mascara = mascara[:inicio] + mascara[fin:]
    if agrupa:
        disparadas.append(AGRUPA_AGREGADO)
        problemas += agrupa
    if _SUMA_DE_LOTE.search(mascara) and not re.search(r"\brepresenta_al_lote\b", mascara, re.I):
        disparadas.append(LOTE)
        problemas.append(f"importe_lote se repite en cada adjudicatario del lote: suma {SUMA_DE_LOTES}")
    nombres = _nombres(mascara)
    if nombres:
        disparadas.append(NOMBRE)
        problemas += nombres
    if junta_libros(sql):
        disparadas.append(LIBROS_EN_UNA_COLUMNA)
        problemas.append(MENSAJE_LIBROS_EN_UNA_COLUMNA)
    return Revision(sql, tuple(disparadas), tuple(problemas))


def pista(revision: Revision) -> str:
    """Lo que vuelve al modelo con el reintento: los problemas, en una línea."""
    return "; ".join(revision.problemas)
