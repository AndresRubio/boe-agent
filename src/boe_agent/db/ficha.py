"""La ficha de una entidad: lo que recibió en concesiones y lo que ganó en
contratos, en dos bloques que no se suman nunca, más las filas de
`v_cobertura` de los dos libros y las de `v_cobertura_paginas`, todo leído en
la misma instantánea.

Capa `db/`: recibe una conexión abierta, lee y devuelve dataclasses
congeladas. No abre ni cierra la conexión, no aplica ninguna migración, no
escribe nada, no sale a la red y no importa nada de `comandos/`.

Invariantes:
- Ningún campo de `Ficha` guarda una cifra calculada con los dos libros.
- El dinero de concesiones es `ayuda_equivalente` y el de contratos
  `importe_propio` de `v_adjudicacion` (S9c): el importe de la fila si el
  lote tiene un solo adjudicatario, `NULL` si lo comparte; `importe` no se
  lee. El dinero de un lote compartido va aparte, en `compartidos`, con el
  `importe_lote` del lote entero (nunca sumado: es el mismo importe en
  cada adjudicatario).
- Una concesión es de una `clave` por la misma regla con la que
  `db/entidades.py::_resolver` construye la dimensión (diseño §2.3.1):
  así la cuenta de una ficha es la suma de las `veces` de sus grafías,
  **fuera de la deriva `DerivaNifIdPersona`**. Si un NIF aparece con dos
  `id_persona`, `_resolver` atribuye la fila sin NIF por la entidad
  almacenada ANTES de proyectar y la proyección guarda después sólo el
  menor; el enlace viejo `id_persona -> NIF` deja de estar guardado en
  ningún sitio, y ningún SQL sobre el estado posterior puede
  reconstruirlo: esa fila sale en `idp:N` (fijado en
  `test_bajo_deriva_nif_id_persona_la_ficha_y_la_dimension_se_separan`).
- Un contrato es de un NIF si `upper(nif_adjudicatario)` lo es: el
  parser del BOE no pasa el NIF a mayúsculas.
- Una entidad `idp:` no tiene bloque de contratos (`NoAplica`) y no se
  lanza ninguna consulta a `contrato` por ella.
- Las compañeras y el periodo son filas de `v_cobertura` tal cual, y las
  compañeras de las páginas (A2b+A3b, `lote sin CPV legible` y
  `adjudicatario sin marca PYME`) filas de `v_cobertura_paginas` tal cual;
  esta ficha no define ninguna cifra de cobertura propia.
- Lo que se compró va por código CPV del anuncio (`v_cpv_anuncio`), sin
  euros: un anuncio con varios códigos cuenta en cada uno, y sumar por código
  repetiría el dinero propio. La marca PYME es la de cada adjudicación
  (`v_adjudicacion_pyme`); `con_marca_pyme` cuenta las marcadas y nunca lee
  `NULL` como "no PYME".
- Un texto se busca en los dos libros (`buscar_entidades` y
  `buscar_adjudicatarios`, P3b) y las coincidencias se funden por `clave`;
  una coincidencia sin NIF completo nunca es candidata, pero se cuenta en
  `sin_ficha`. Las cuentas de los dos libros van en columnas separadas y
  nunca se suman, tampoco para ordenar.

Spec: `docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md` §2.3.
Spec: `docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md` §2.3.
Spec: `docs/superpowers/specs/2026-10-19-unidad-a2b-a3b-paginas-design.md` DAb-4.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import psycopg

from boe_agent.db.entidades import FUENTE
from boe_agent.db.lectura import FUNCION_DE_0029, exigir_funciones, leer_varias
from boe_agent.dominio.entrada_ficha import Nif, Texto

#: Las relaciones que lee la ficha. `comandos/ficha.py` les suma las de
#: `comandos/cobertura.py`, porque `v_cobertura` lee muchas más.
TABLAS_EXIGIDAS = (
    "entidad", "entidad_nombre", "concesion", "v_adjudicacion", "v_cobertura",
    "v_adjudicacion_pyme", "v_cpv_anuncio", "v_cobertura_paginas",
)

#: `exigir_tablas` sólo mira relaciones: una base migrada hasta `0017`
#: tiene todas las tablas y no la función, y sin esto el primer `SELECT`
#: fallaría con `UndefinedFunction` en vez de decir qué falta.
FUNCIONES_DE_BUSQUEDA = ("buscar_entidades(text)", "buscar_adjudicatarios(text)")

#: Las funciones que exige una búsqueda por texto: las dos de búsqueda y la
#: de `0029`. La de `0029` va aquí porque, tras resolver un texto, se lee la
#: ficha, y la ficha lee `importe_propio` de `v_adjudicacion`, una columna
#: que una base en `0028` no tiene. Una búsqueda por NIF no pasa por aquí:
#: `resolver` devuelve el NIF sin consultar la base, y es `leer_ficha` quien
#: exige entonces la función de `0029`.
FUNCIONES_EXIGIDAS = (*FUNCIONES_DE_BUSQUEDA, FUNCION_DE_0029)

MAXIMO_CANDIDATAS = 20

#: Las dos figuras de `v_cobertura` que dicen qué días se miraron.
FIGURAS_DE_PERIODO = ("ventanas del mes barridas", "completitud del sumario")

#: Sus filas con ventana, por libro y ventana; el parámetro `figuras` es
#: `list(FIGURAS_DE_PERIODO)`. Una sola definición para la ficha y para el
#: bloque del periodo de `comandos/metricas.py` (A8).
CONSULTA_PERIODO = (
    "SELECT libro, figura, ventana, numerador, denominador, poblacion FROM v_cobertura"
    " WHERE ventana IS NOT NULL AND figura = ANY(%(figuras)s) ORDER BY libro, ventana"
)


@dataclass(frozen=True)
class Unica:
    """Lo pedido es una sola clave (`nif:X` o `idp:N`). `sin_ficha` cuenta
    los contratos que también casaron sin NIF completo (P3b)."""

    clave: str
    sin_ficha: int = 0


@dataclass(frozen=True)
class Candidatas:
    """Lo pedido coincide con varias claves: las primeras
    `MAXIMO_CANDIDATAS` y `total`, la cuenta verdadera. Cada fila es
    `(clave, nombre, grafias_concesiones, veces_concesiones,
    grafias_contratos, adjudicaciones)`, con `None` en el par del libro en
    el que no casó."""

    filas: tuple[tuple, ...]
    total: int
    sin_ficha: int = 0


@dataclass(frozen=True)
class Ninguna:
    """Lo pedido no coincide con ninguna clave; `sin_ficha` cuenta los
    contratos que casaron sin NIF completo."""

    sin_ficha: int = 0


@dataclass(frozen=True)
class Cabecera:
    """La fila de `entidad`, o `None` en los dos campos si no la hay (un NIF
    que sólo está en contratos)."""

    clave: str
    nombre_preferido: str | None
    tipo_entidad: str | None


@dataclass(frozen=True)
class BloqueConcesiones:
    """Lo que la entidad recibió en concesiones vigentes, en `ayuda_equivalente`."""

    n: int
    ayuda_equivalente: Decimal
    desde: date | None
    hasta: date | None
    por_convocante: tuple[tuple, ...]
    por_convocatoria: tuple[tuple, ...]


@dataclass(frozen=True)
class BloqueContratos:
    """Lo que el NIF ganó en contratos vigentes. `n` cuenta cada
    adjudicación (una por lote y adjudicatario); `importe_propio` suma sólo
    los lotes que ganó él solo; `compartidos` lista los lotes que comparte,
    cada uno `(documento_id, lote, adjudicatarios_del_lote, importe_lote)`.

    A2b+A3b: `por_cpv` es `(cpv_codigo, cpv_etiquetas, anuncios, lotes)`
    por código del anuncio (`None` en los dos primeros para lo que no tiene
    código legible); `lotes` cuenta sus adjudicaciones, que para un
    adjudicatario son los lotes que ganó, con el nombre que `0034` (d) da a
    las cuentas por código; `con_marca_pyme`, cuántas de las `n`
    adjudicaciones marca el BOE como PYME; `marca_por_adjudicacion`,
    `(documento_id, lote, es_pyme)` de cada una en el orden de `por_anuncio`.
    Por qué `con_marca_pyme` es `None` por defecto y no `0`: un bloque
    construido sin leerlo no imprime la línea, donde `0` imprimiría un `0/n`
    falso.

    Por qué `importe_propio` y no `importe_adjudicacion` (S9c): un lote con
    varios adjudicatarios publica un solo importe, y atribuírselo entero a
    cada uno lo contaría varias veces. El de un lote compartido no es de
    ninguno, y por eso va en `compartidos` y no en la suma."""

    nif: str
    n: int
    importe_propio: Decimal
    anuncios: int
    por_organo: tuple[tuple, ...]
    por_anuncio: tuple[tuple, ...]
    compartidos: tuple[tuple, ...] = ()
    por_cpv: tuple[tuple, ...] = ()
    con_marca_pyme: int | None = None
    marca_por_adjudicacion: tuple[tuple, ...] = ()


@dataclass(frozen=True)
class NoAplica:
    """Una entidad `idp:` no tiene bloque de contratos: no es un resultado vacío."""

    motivo: str = "sin NIF, el BOE sólo se cruza por NIF"


@dataclass(frozen=True)
class Ficha:
    """La ficha entera. Ningún campo guarda una cifra de los dos libros."""

    cabecera: Cabecera
    grafias_concesiones: tuple[tuple[str, int], ...]
    grafias_boe: tuple[tuple[str, int], ...]
    concesiones: BloqueConcesiones
    contratos: BloqueContratos | NoAplica
    companeras: tuple[tuple, ...]
    periodo: tuple[tuple, ...]
    companeras_paginas: tuple[tuple, ...] = ()

    @property
    def vacia(self) -> bool:
        """Ningún libro tiene filas para esta clave."""
        sin_contratos = isinstance(self.contratos, NoAplica) or self.contratos.n == 0
        return self.concesiones.n == 0 and sin_contratos


#: Las concesiones vigentes de `%(clave)s`, por la regla de
#: `db/entidades.py::_resolver`: con NIF, la del NIF; sin él, la del menor
#: NIF visto con su `id_persona` en `concesion` vigente; si no hay, la de la
#: entidad almacenada con ese `id_persona`; si tampoco, `idp:`. Los dos
#: `LEFT JOIN` no multiplican filas: `nif_de_idp` agrupa por `id_persona` y
#: `entidad.id_persona` es único (`entidad_id_persona_unico`). El `min` va
#: con `COLLATE "C"` porque el de `_resolver` es el `min` de Python, que
#: compara por punto de código: con la colación de la base, dos NIF que no
#: fueran sólo mayúsculas y dígitos podrían ordenarse al revés.
_PROPIAS = """
WITH nif_de_idp AS (
    SELECT id_persona, min(nif_beneficiario COLLATE "C") AS nif
    FROM concesion
    WHERE valid_to IS NULL AND nif_beneficiario IS NOT NULL
    GROUP BY id_persona
),
propias AS (
    SELECT c.*
    FROM concesion c
    LEFT JOIN nif_de_idp p
      ON c.nif_beneficiario IS NULL AND p.id_persona = c.id_persona
    LEFT JOIN entidad e
      ON c.nif_beneficiario IS NULL AND e.id_persona = c.id_persona AND e.nif IS NOT NULL
    WHERE c.valid_to IS NULL
      AND CASE
            WHEN c.nif_beneficiario IS NOT NULL THEN 'nif:' || c.nif_beneficiario
            WHEN p.nif IS NOT NULL THEN 'nif:' || p.nif
            WHEN e.nif IS NOT NULL THEN 'nif:' || e.nif
            ELSE 'idp:' || c.id_persona
          END = %(clave)s
)
"""

_CONSULTAS_COMUNES = {
    "cabecera": (
        "SELECT clave, nombre_preferido, tipo_entidad FROM entidad WHERE clave = %(clave)s"
    ),
    "grafias_concesiones": (
        "SELECT nombre_raw, veces FROM entidad_nombre"
        " WHERE entidad_clave = %(clave)s AND fuente = %(fuente)s AND veces > 0"
        " ORDER BY veces DESC, nombre_raw"
    ),
    "concesiones": _PROPIAS + (
        "SELECT count(*), coalesce(sum(ayuda_equivalente), 0),"
        " min(fecha_concesion), max(fecha_concesion) FROM propias"
    ),
    "por_convocante": _PROPIAS + (
        "SELECT nivel1, nivel2, nivel3, count(*), sum(ayuda_equivalente) FROM propias"
        " GROUP BY nivel1, nivel2, nivel3 ORDER BY 5 DESC, 1, 2, 3"
    ),
    "por_convocatoria": _PROPIAS + (
        "SELECT id_convocatoria, convocatoria, count(*), sum(ayuda_equivalente) FROM propias"
        " GROUP BY id_convocatoria, convocatoria ORDER BY 4 DESC, 1"
    ),
    "companeras": (
        "SELECT libro, figura, ventana, numerador, denominador, poblacion FROM v_cobertura"
        " WHERE ventana IS NULL ORDER BY libro, figura"
    ),
    "periodo": CONSULTA_PERIODO,
    "companeras_paginas": (
        "SELECT libro, figura, ventana, numerador, denominador, poblacion"
        " FROM v_cobertura_paginas WHERE ventana IS NULL ORDER BY libro, figura"
    ),
}

#: `v_adjudicacion` ya es sólo lo vigente. `importe_propio` es `NULL` en un
#: lote compartido: `sum` lo ignora y el orden lo deja al final.
_DEL_NIF = "FROM v_adjudicacion WHERE upper(nif_adjudicatario) = %(nif)s"

_CONSULTAS_DE_CONTRATOS = {
    "grafias_boe": (
        f"SELECT adjudicatario_raw, count(*) {_DEL_NIF}"
        " GROUP BY adjudicatario_raw ORDER BY 2 DESC, 1"
    ),
    "contratos": (
        "SELECT count(*), coalesce(sum(importe_propio), 0), count(DISTINCT documento_id)"
        f" {_DEL_NIF}"
    ),
    "contratos_por_organo": (
        f"SELECT nif_organo, organo_raw, count(*), sum(importe_propio) {_DEL_NIF}"
        " GROUP BY nif_organo, organo_raw ORDER BY 4 DESC NULLS LAST, 1, 2"
    ),
    "contratos_por_anuncio": (
        f"SELECT documento_id, lote, importe_propio {_DEL_NIF}"
        " ORDER BY importe_propio DESC NULLS LAST, documento_id, lote"
    ),
    "contratos_compartidos": (
        f"SELECT documento_id, lote, adjudicatarios_del_lote, importe_lote {_DEL_NIF}"
        " AND adjudicatarios_del_lote > 1"
        " ORDER BY importe_lote DESC, documento_id, lote"
    ),
    # Un código con dos etiquetas del BOE sale con las dos, como en
    # `v_metrica_cpv`; lo que no tiene código legible, en la fila `NULL`.
    "contratos_por_cpv": (
        "SELECT c.cpv_codigo,"
        " string_agg(DISTINCT c.cpv_etiqueta, ' | ' ORDER BY c.cpv_etiqueta),"
        " count(DISTINCT a.documento_id), count(*)"
        " FROM v_adjudicacion AS a"
        " LEFT JOIN v_cpv_anuncio AS c ON c.documento_id = a.documento_id"
        " WHERE upper(a.nif_adjudicatario) = %(nif)s"
        " GROUP BY c.cpv_codigo"
        " ORDER BY 4 DESC, 3 DESC, 1 NULLS LAST"
    ),
    "contratos_marca_pyme": (
        "SELECT documento_id, lote, es_pyme FROM v_adjudicacion_pyme"
        " WHERE upper(nif_adjudicatario) = %(nif)s"
        " ORDER BY importe_propio DESC NULLS LAST, documento_id, lote"
    ),
}


def _fundir(
    en_concesiones: Sequence[tuple], en_contratos: Sequence[tuple]
) -> tuple[list[tuple], int]:
    """Funde por `clave` las filas de `buscar_entidades` (`clave, nombre,
    grafías, veces`) y las de `buscar_adjudicatarios` (sus ocho columnas) y
    devuelve `(candidatas ordenadas, sin_ficha)`. No toca la base.

    Por qué el orden es lexicográfico y no una suma: concesiones primero
    (`veces` descendente), después contratos (`adjudicaciones`
    descendente), después la clave. Sumar las dos cuentas para ordenar
    sería sumar los dos libros."""
    por_clave: dict[str, list] = {}
    for clave, nombre, grafias, veces in en_concesiones:
        por_clave[clave] = [clave, nombre, grafias, veces, None, None]
    sin_ficha = 0
    for clave, _nif, nombre, grafias, adjudicaciones, con_ficha, _doc, _lote in en_contratos:
        if not con_ficha:
            sin_ficha += 1
            continue
        fila = por_clave.setdefault(clave, [clave, nombre, None, None, None, None])
        fila[4], fila[5] = grafias, adjudicaciones

    def orden(f: list) -> tuple:
        return (f[3] is None, -(f[3] or 0), f[5] is None, -(f[5] or 0), f[0])

    return [tuple(f) for f in sorted(por_clave.values(), key=orden)], sin_ficha


def resolver(conn: psycopg.Connection, entrada: Nif | Texto) -> Unica | Candidatas | Ninguna:
    """De lo que se pidió a una clave, a una lista de candidatas o a nada.
    Un `Nif` se resuelve sin consultar (una clave `nif:` que sólo tenga
    contratos no tiene fila en `entidad` y aun así tiene ficha); un `Texto`
    pasa por `buscar_entidades` y `buscar_adjudicatarios` en una sola
    instantánea (`leer_varias`) y se funde por clave (`_fundir`). Lanza
    `EsquemaIncompleto` si falta una tabla o una función (las de búsqueda y
    la de `0029`). No sale a la red.

    Transacción: la de `leer` para comprobar las funciones y la de
    `leer_varias` para las dos búsquedas, deshechas las dos.

    Por qué nunca elige: con varias coincidencias, quedarse con la primera
    sería publicar la ficha de alguien que el usuario no pidió."""
    if isinstance(entrada, Nif):
        return Unica(f"nif:{entrada.valor}")
    exigir_funciones(conn, tablas=TABLAS_EXIGIDAS, firmas=FUNCIONES_EXIGIDAS)
    filas = leer_varias(
        conn,
        tablas=TABLAS_EXIGIDAS,
        consultas={
            "concesiones": (
                "SELECT clave, nombre_preferido, grafias_coincidentes, veces_coincidentes"
                " FROM buscar_entidades(%s)",
                (entrada.valor,),
            ),
            "contratos": ("SELECT * FROM buscar_adjudicatarios(%s)", (entrada.valor,)),
        },
    )
    candidatas, sin_ficha = _fundir(filas["concesiones"], filas["contratos"])
    if not candidatas:
        return Ninguna(sin_ficha)
    if len(candidatas) == 1:
        return Unica(candidatas[0][0], sin_ficha)
    return Candidatas(tuple(candidatas[:MAXIMO_CANDIDATAS]), len(candidatas), sin_ficha)


def leer_ficha(
    conn: psycopg.Connection, clave: str, *, tablas: Sequence[str] = TABLAS_EXIGIDAS
) -> Ficha:
    """Lee la ficha de `clave` (`nif:X` o `idp:N`) en una sola instantánea
    con `leer_varias`. Lanza `EsquemaIncompleto` si falta alguna de
    `tablas` o la función de `0029`. No sale a la red.

    Transacción: la de `leer` para comprobar `0029` y la de `leer_varias`,
    `REPEATABLE READ`, deshechas las dos.

    Por qué una sola instantánea: los totales y las compañeras tienen que
    describir el mismo estado de la base.

    Por qué comprueba aquí `0029` y no sólo `resolver`: un `Nif` no pasa por
    la búsqueda, y la ficha por NIF lee `importe_propio` y las compañeras de
    `v_adjudicacion`; una base `0028` tiene la vista pero no esas columnas,
    y el primer `SELECT` fallaría con `UndefinedColumn`."""
    exigir_funciones(conn, tablas=tablas, firmas=(FUNCION_DE_0029,))
    nif = clave.removeprefix("nif:") if clave.startswith("nif:") else None
    parametros = {
        "clave": clave, "nif": nif, "figuras": list(FIGURAS_DE_PERIODO), "fuente": FUENTE,
    }
    consultas = dict(_CONSULTAS_COMUNES)
    if nif is not None:
        consultas.update(_CONSULTAS_DE_CONTRATOS)
    filas = leer_varias(
        conn,
        tablas=tablas,
        consultas={
            nombre: (sql, parametros if "%(" in sql else None)
            for nombre, sql in consultas.items()
        },
    )

    cabecera = filas["cabecera"]
    n, euros, desde, hasta = filas["concesiones"][0]
    contratos: BloqueContratos | NoAplica = NoAplica()
    if nif is not None:
        m, adjudicado, anuncios = filas["contratos"][0]
        marcas = tuple(filas["contratos_marca_pyme"])
        contratos = BloqueContratos(
            nif, m, adjudicado, anuncios,
            tuple(filas["contratos_por_organo"]), tuple(filas["contratos_por_anuncio"]),
            tuple(filas["contratos_compartidos"]),
            por_cpv=tuple(filas["contratos_por_cpv"]),
            con_marca_pyme=sum(1 for *_, es_pyme in marcas if es_pyme is True),
            marca_por_adjudicacion=marcas,
        )
    return Ficha(
        cabecera=Cabecera(clave, *cabecera[0][1:]) if cabecera else Cabecera(clave, None, None),
        grafias_concesiones=tuple(filas["grafias_concesiones"]),
        grafias_boe=tuple(filas.get("grafias_boe", ())),
        concesiones=BloqueConcesiones(
            n, euros, desde, hasta,
            tuple(filas["por_convocante"]), tuple(filas["por_convocatoria"]),
        ),
        contratos=contratos,
        companeras=tuple(filas["companeras"]),
        periodo=tuple(filas["periodo"]),
        companeras_paginas=tuple(filas["companeras_paginas"]),
    )
