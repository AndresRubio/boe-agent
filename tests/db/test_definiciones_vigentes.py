"""Reglas sobre el esquema VIGENTE, leídas en el catálogo de una base migrada.

**Por qué existe.** Las ataduras de texto de cada migración (los antiguos
`tests/db/*_texto.py`) leían un fichero numerado: "`0019` no define cobertura",
"`0025` lleva `upper()`". Con las 31 congeladas
(`tests/db/test_migraciones_congeladas.py`), cualquier cosa que esas ataduras
pudieran ver en su fichero ya la ve la huella; lo que todavía vale es la
REGLA, y la regla es sobre lo que corre hoy.

**Por qué el catálogo y no el texto de las migraciones.** La primera versión
de este fichero reconstruía "la última definición" leyendo `migraciones/` con
expresiones regulares, y cada forma de SQL que no previó era un hueco: un
nombre cualificado (`public.v_x`) o entrecomillado, un `CREATE INDEX IF NOT
EXISTS`, un `DROP` posterior, un `;` dentro de un literal, un `ALTER FUNCTION
... VOLATILE` que no reescribe el cuerpo. Aquí se aplican TODAS las migraciones
a una base de test y se lee lo que PostgreSQL guarda: `pg_get_viewdef`,
`pg_get_functiondef`, los atributos de `pg_proc` y `pg_indexes`. Es lo que
corre, en su forma canónica -- nombres cualificados por la consulta, `LIKE`
escrito `~~`, `'spanish'::regconfig` --, así que las expresiones de aquí se
escriben contra esa forma y no contra la de quien escribió la migración. Las
vistas y los índices no guardan comentarios; los cuerpos de las funciones sí,
y se quitan antes de buscar.

**Qué entra aquí.** Las reglas de P7 (§2.1 punto 3 del diseño) y de P7b
(`upper(nif_adjudicatario)`), y el `COLLATE "C"` de `buscar_adjudicatarios`,
por decisión del dueño (2026-10-13). El resto entró porque, mutada su última
definición, ningún test de comportamiento de su área se puso rojo; cada clase
dice qué mutación fue. Lo que un test de comportamiento ya ve no se repite
aquí: `test_vistas.py`, `test_metricas.py`, `test_busqueda.py` y
`test_adjudicatarios.py` lo atan sobre una base de verdad.

Una base por módulo, migrada una vez: las reglas sólo leen el catálogo. Cada
test junta todos los infractores en un solo mensaje.
"""

from __future__ import annotations

import re
import uuid
from typing import NamedTuple
from urllib.parse import urlsplit, urlunsplit

import pytest
from psycopg import sql

from boe_agent.db.conexion import conectar
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from tests.apoyo.migracion_texto import sin_comentarios
from tests.apoyo.p7 import PROHIBIDOS

pytestmark = pytest.mark.db

#: Hoy son catorce: las siete de `0019`, `v_metrica_procedimiento` (`0026`),
#: `v_metrica_ruta` (`0027`), las tres de contratos de `0035` (A5) y
#: `v_metrica_cpv` y `v_metrica_pyme` de `0039` (A2b+A3b). Una métrica nueva
#: sube la cuenta a propósito.
CUANTAS_METRICAS = 14


class Funcion(NamedTuple):
    """Una definición de `pg_proc`. `volatilidad` es `provolatile`: `i`
    (IMMUTABLE), `s` (STABLE) o `v` (VOLATILE)."""

    definicion: str
    volatilidad: str
    estricta: bool
    lenguaje: str


class Catalogo(NamedTuple):
    #: nombre -> `pg_get_viewdef(oid, true)`, vistas y vistas materializadas.
    vistas: dict[str, str]
    #: nombre -> cada sobrecarga, con `pg_get_functiondef` sin comentarios.
    funciones: dict[str, list[Funcion]]
    #: nombre -> `indexdef`.
    indices: dict[str, str]

    def vista(self, nombre: str) -> str:
        assert nombre in self.vistas, (
            f"la vista {nombre!r} no existe tras aplicar migraciones/: su "
            f"desaparición es un rojo, no un motivo para saltarse la regla"
        )
        return self.vistas[nombre]

    def funcion(self, nombre: str) -> list[Funcion]:
        assert self.funciones.get(nombre), f"la función {nombre!r} no existe tras aplicar migraciones/"
        return self.funciones[nombre]

    def indice(self, nombre: str) -> str:
        assert nombre in self.indices, f"el índice {nombre!r} no existe tras aplicar migraciones/"
        return self.indices[nombre]

    def metricas(self) -> list[str]:
        return sorted(v for v in self.vistas if v.startswith("v_metrica_"))


@pytest.fixture(scope="module")
def catalogo(dsn_contenedor) -> Catalogo:
    """Una base nueva con `migraciones/` entero aplicado, leída una vez."""
    nombre_bd = f"test_{uuid.uuid4().hex}"
    admin = conectar(dsn_contenedor)
    admin.autocommit = True
    try:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nombre_bd)))
    finally:
        admin.close()
    try:
        conn = conectar(urlunsplit(urlsplit(dsn_contenedor)._replace(path=f"/{nombre_bd}")))
        try:
            aplicar(conn, DIRECTORIO_POR_DEFECTO)
            vistas: dict[str, str] = dict(
                conn.execute(
                    "SELECT c.relname, pg_get_viewdef(c.oid, true) FROM pg_class c"
                    " JOIN pg_namespace n ON n.oid = c.relnamespace"
                    " WHERE c.relkind IN ('v', 'm') AND n.nspname = current_schema()"
                ).fetchall()
            )
            funciones: dict[str, list[Funcion]] = {}
            for nombre, definicion, volatilidad, estricta, lenguaje in conn.execute(
                "SELECT p.proname, pg_get_functiondef(p.oid), p.provolatile, p.proisstrict, l.lanname"
                " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
                " JOIN pg_language l ON l.oid = p.prolang"
                " WHERE n.nspname = current_schema() AND p.prokind = 'f'"
            ).fetchall():
                funciones.setdefault(nombre, []).append(
                    Funcion(sin_comentarios(definicion), volatilidad, estricta, lenguaje)
                )
            indices: dict[str, str] = dict(
                conn.execute(
                    "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = current_schema()"
                ).fetchall()
            )
        finally:
            conn.close()
    finally:
        admin = conectar(dsn_contenedor)
        admin.autocommit = True
        try:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(nombre_bd)))
        finally:
            admin.close()
    return Catalogo(vistas, funciones, indices)


def _fuera_de_literales(definicion: str) -> list[tuple[int, int]]:
    """`(posición, profundidad de paréntesis)` de cada carácter que no está
    dentro de un literal `'...'`. Los paréntesis de un literal (`'(nulo)'`)
    no cuentan, y un `''` escapado abre y cierra a la vez."""
    salida, profundidad, en_literal = [], 0, False
    for pos, caracter in enumerate(definicion):
        if caracter == "'":
            en_literal = not en_literal
            continue
        if en_literal:
            continue
        if caracter == "(":
            profundidad += 1
        elif caracter == ")":
            profundidad -= 1
        salida.append((pos, profundidad))
    return salida


def _ramas(definicion: str) -> list[str]:
    """Las ramas del `UNION ALL` de nivel superior: los de una subconsulta o
    de un literal no parten."""
    nivel_cero = {pos for pos, profundidad in _fuera_de_literales(definicion) if profundidad == 0}
    cortes = [
        m for m in re.finditer(r"\bUNION\s+ALL\b", definicion, flags=re.IGNORECASE) if m.start() in nivel_cero
    ]
    inicios = [0, *(m.end() for m in cortes)]
    finales = [*(m.start() for m in cortes), len(definicion)]
    return [definicion[i:f] for i, f in zip(inicios, finales)]


def _clausulas_filter(definicion: str) -> list[str]:
    """El interior de cada `FILTER (WHERE ...)`, hasta su paréntesis de
    cierre: una condición con paréntesis propios (`(a OR b) AND c IS NULL`)
    no se corta en el primero."""
    profundidad_en = dict(_fuera_de_literales(definicion))
    clausulas = []
    for marca in re.finditer(r"\bFILTER\s*\(\s*WHERE\b", definicion, flags=re.IGNORECASE):
        apertura = definicion.index("(", marca.start())
        dentro = profundidad_en[apertura]
        cierre = next(
            (p for p in range(apertura + 1, len(definicion)) if profundidad_en.get(p) == dentro - 1),
            len(definicion),
        )
        clausulas.append(definicion[marca.end() : cierre])
    return clausulas


def _infractores(lista: list[str], que: str) -> str:
    return f"{que}:\n  " + "\n  ".join(lista)


class TestNingunaMetricaDefineCobertura:
    """P7, diseño `2026-09-23-unidad-p7-metricas-design.md` §2.1 punto 3: las
    cuotas de lo que falta tienen UNA definición, `v_cobertura`, y ninguna
    métrica lleva una copia. Sale de `test_metricas_texto.py` y de las ataduras
    de `0025`, `0026`, `0027` y `0029`, cada una sobre su propio fichero.

    `v_ruta_convocatoria` no es una métrica pero alimenta `v_metrica_ruta`, y
    P5b le puso las mismas dos guardas de cobertura. Van aquí porque ningún test
    de comportamiento las ve: con una columna `count(*) FILTER (WHERE
    c.nif_beneficiario IS NULL)` añadida a su cuerpo, los 390 tests de la ruta,
    las métricas, la guarda de `importe` y la web siguieron verdes (medido el
    2026-10-13).

    `test_son_doce` y `test_ningun_predicado_de_cobertura` son la única copia
    de estas dos reglas: el escenario BDD de P7 que las repetía sobre
    `pg_get_viewdef` se borró con la decisión B (2026-10-14), después de ver
    que cada una de sus mutaciones ponía rojo a este lado."""

    def _vistas(self, catalogo: Catalogo) -> list[str]:
        return [*catalogo.metricas(), "v_ruta_convocatoria"]

    def test_son_doce(self, catalogo):
        assert len(catalogo.metricas()) == CUANTAS_METRICAS, catalogo.metricas()

    def test_ningun_predicado_de_cobertura(self, catalogo):
        infractores = []
        for vista in self._vistas(catalogo):
            definicion = catalogo.vista(vista)
            for nombre, patron in PROHIBIDOS.items():
                encontrado = re.search(patron, definicion, flags=re.IGNORECASE)
                if encontrado:
                    infractores.append(f"{vista}: {nombre} ({encontrado.group(0)!r})")
        assert not infractores, _infractores(
            infractores, "cifras que son de `v_cobertura`, dentro de una métrica"
        )

    def test_ningun_filter_sobre_un_nulo(self, catalogo):
        infractores = [
            f"{vista}: FILTER (WHERE{clausula})"
            for vista in self._vistas(catalogo)
            for clausula in _clausulas_filter(catalogo.vista(vista))
            if re.search(r"\bIS\s+NULL\b", clausula, flags=re.IGNORECASE)
        ]
        assert not infractores, _infractores(
            infractores, "`FILTER (WHERE ... IS NULL)` es una cuota de lo que falta"
        )

    def test_cada_rama_empieza_por_su_libro(self, catalogo):
        infractores = [
            f"{vista}: la rama {i} no empieza por su libro: {' '.join(rama.split())[:80]}…"
            for vista in catalogo.metricas()
            for i, rama in enumerate(_ramas(catalogo.vista(vista)), start=1)
            if not re.match(
                r"\s*SELECT\s+'(concesiones|contratos)'::text\s+AS\s+libro\s*,", rama, flags=re.IGNORECASE
            )
        ]
        assert not infractores, _infractores(infractores, "métricas sin `libro` delante")


class TestElNifDelAdjudicatarioVaEnMayusculas:
    """P7b (`0025`, y `0029` después): una métrica lee el NIF del adjudicatario
    como `upper(nif_adjudicatario)`, la identidad de la ficha y de
    `buscar_adjudicatarios`. Uno desnudo separa `b12345678` de `B12345678`.
    `pg_get_viewdef` cualifica la columna (`upper(v_adjudicacion.nif_adjudicatario)`)."""

    def test_ningun_nif_adjudicatario_sin_upper(self, catalogo):
        infractores = []
        for vista in catalogo.metricas():
            definicion = catalogo.vista(vista)
            desnudos = [
                m.group(0)
                for m in re.finditer(r"(?:\b\w+\.)?\bnif_adjudicatario\b", definicion)
                if not re.search(r"\bupper\(\s*$", definicion[: m.start()], flags=re.IGNORECASE)
            ]
            if desnudos:
                infractores.append(f"{vista}: {len(desnudos)} sin upper() ({desnudos[0]})")
        assert not infractores, _infractores(infractores, "`nif_adjudicatario` sin `upper()`")


class TestElDesempatePorPuntoDeCodigo:
    """El contenedor de test usa la colación por defecto del sistema, que ya
    ordena byte a byte: ningún test en tiempo de ejecución puede ver la
    diferencia entre llevar `COLLATE "C"` y no llevarlo, así que se ata a la
    DEFINICIÓN vigente en vez de al comportamiento.

    El representante de un lote (`v_adjudicacion`, `0029`) va por lo mismo:
    pedir la clave MÁS ALTA lo ve `test_vistas.py`, pero sin el `COLLATE "C"`
    los 880 tests de vistas, métricas, ficha, roles y web siguieron verdes
    (medido el 2026-10-13). Los dos desempates de `0035` (A5) van por lo mismo:
    `tests/db/test_metricas_contratos.py` ve qué fila gana un empate, pero no en
    qué colación."""

    def _buscar_adjudicatarios(self, catalogo: Catalogo) -> list[str]:
        return [" ".join(f.definicion.split()) for f in catalogo.funcion("buscar_adjudicatarios")]

    def test_la_grafia_preferida_desempata_con_collate_c(self, catalogo):
        for definicion in self._buscar_adjudicatarios(catalogo):
            assert re.search(r'\badjudicatario_raw COLLATE "C"', definicion), definicion[:200]

    def test_el_orden_final_desempata_el_nombre_con_collate_c(self, catalogo):
        for definicion in self._buscar_adjudicatarios(catalogo):
            assert re.search(r'\bnombre COLLATE "C"', definicion), definicion[:200]

    def test_el_top3_del_organo_desempata_el_nif_con_collate_c(self, catalogo):
        # A5 (`0035`, DA5-2): el puesto de cada adjudicatario en el top-3.
        definicion = " ".join(catalogo.vista("v_metrica_concentracion_organo_top3").split())
        assert re.search(
            r'ORDER BY (?:\w+\.)?euros DESC, \(?(?:\w+\.)?nif COLLATE "C"\)?\)', definicion
        ), "el top-3 del órgano no desempata el NIF en `COLLATE \"C\"`"

    def test_el_organo_principal_desempata_con_collate_c(self, catalogo):
        # A5 (`0035`, DA5-2): el órgano principal de un adjudicatario.
        definicion = " ".join(catalogo.vista("v_metrica_dependencia_adjudicatario").split())
        assert re.search(
            r'array_agg\((?:\w+\.)?nif_organo ORDER BY (?:\w+\.)?euros DESC,'
            r' \(?(?:\w+\.)?nif_organo COLLATE "C"\)?\)',
            definicion,
        ), "el órgano principal no desempata en `COLLATE \"C\"`"

    def test_el_representante_del_lote_es_la_clave_mas_baja_en_c(self, catalogo):
        definicion = " ".join(catalogo.vista("v_adjudicacion").split())
        assert re.search(
            r"row_number\(\) OVER \(\w+ ORDER BY \(?clave_adjudicatario\([^)]*\) COLLATE \"C\"\)?\)"
            r" = 1 AS representa_al_lote\b",
            definicion,
        ), "`representa_al_lote` no es la clave más baja en `COLLATE \"C\"`"

    def test_la_etiqueta_del_cpv_desempata_con_collate_c(self, catalogo):
        # A2b (`0039`, DA2b-1): si dos filas de un anuncio dieran dos etiquetas
        # a un código, `DISTINCT ON` se queda con la menor byte a byte.
        definicion = " ".join(catalogo.vista("v_cpv_anuncio").split())
        assert re.search(
            r'ORDER BY (?:\w+\.)?documento_id, (?:\w+\.)?cpv_codigo,'
            r' \(?"?substring"?\(.*\) COLLATE "C"\)?;?$',
            definicion,
        ), "la etiqueta del CPV no desempata en `COLLATE \"C\"`"


class TestLaMascaraSeEscribeUnaVez:
    """`v_adjudicacion` es la definición ÚNICA del predicado de la máscara
    (`tests/dominio/test_mascara.py` ata su patrón a `MASCARA`): las demás
    columnas leen `adjudicatario_sin_clave`. Con `lote_sin_clave` reescrito como
    `bool_and(nif_adjudicatario IS NULL OR nif_adjudicatario LIKE '%*%')`, el
    mismo resultado por otra copia, `test_mascara.py` y los 880 tests de
    vistas, métricas, ficha, roles y web siguieron verdes (medido el
    2026-10-13): dos copias se comportan igual hasta el día exacto en que
    divergen. `pg_get_viewdef` escribe `LIKE` como `~~` (y `NOT LIKE` como
    `!~~`, `ILIKE` como `~~*`)."""

    def test_un_solo_like_en_v_adjudicacion(self, catalogo):
        definicion = catalogo.vista("v_adjudicacion")
        likes = re.findall(r"!?~~\*?|\b(?:NOT\s+)?I?LIKE\b", definicion, flags=re.IGNORECASE)
        assert len(likes) == 1, (
            f"`v_adjudicacion` escribe {len(likes)} `LIKE` ({likes}): el predicado de "
            f"la máscara va una vez, en `adjudicatario_sin_clave`"
        )


class TestLasFilasPorContratoVigente:
    """Desde `0029` el dinero y los lotes de `v_cobertura` cuentan una vez por
    lote, pero tres filas siguen contando FILAS vigentes: cada adjudicatario de
    un lote marco es su propio contrato. Dos de las tres las ve `test_vistas.py`;
    con `comprador sin fila en organo` contando lotes, los 880 tests de vistas,
    métricas, ficha, roles y web siguieron verdes (medido el 2026-10-13)."""

    FIGURAS = ("adjudicatario sin clave", "comprador sin fila en organo", "contrato sin comprador")

    def test_cuentan_filas_y_no_lotes(self, catalogo):
        filas = {
            m.group(1): rama
            for rama in _ramas(catalogo.vista("v_cobertura"))
            for m in [re.match(r"\s*SELECT\s+'contratos'::text\s+AS\s+libro,\s*'([^']*)'::text", rama)]
            if m
        }
        infractores = []
        for figura in self.FIGURAS:
            if figura not in filas:
                infractores.append(f"{figura}: no está")
            elif "'contratos vigentes'" not in filas[figura] or "representa_al_lote" in filas[figura]:
                infractores.append(f"{figura}: ya no cuenta filas vigentes")
        assert not infractores, _infractores(infractores, "v_cobertura")


class TestElLoteCompartidoNoSeLeePorUnNulo:
    """`0029` (S9c): un lote compartido se escribe como tal,
    `adjudicatarios_del_lote > 1`, y nunca como `importe_propio IS NULL`. Hoy las
    dos formas dan lo mismo sólo porque la columna del importe es `NOT NULL`, así
    que ningún test de comportamiento puede distinguirlas: con
    `sum(CASE WHEN importe_propio IS NULL THEN importe_lote END)` en
    `v_metrica_solapamiento`, los 156 tests de vistas, métricas, su esquema y su
    escenario siguieron verdes (revisión adversaria de la ronda 2 de la poda,
    2026-10-14, y repetido el mismo día). La forma `FILTER (WHERE importe_propio
    IS NULL)` ya la caza `TestNingunaMetricaDefineCobertura`, de rebote; ésta,
    en cualquier forma y en cualquier vista."""

    def test_ninguna_vista_pregunta_si_importe_propio_es_nulo(self, catalogo):
        infractores = [
            vista
            for vista, definicion in sorted(catalogo.vistas.items())
            if re.search(r"\bimporte_propio\s+IS\s+(?:NOT\s+)?NULL\b", definicion, flags=re.IGNORECASE)
        ]
        assert not infractores, _infractores(
            infractores,
            "vistas que leen un lote compartido por `importe_propio IS NULL`: se escribe "
            "`adjudicatarios_del_lote > 1`",
        )


class TestLaBusquedaDeAdjudicatariosNoMiraElDinero:
    """P3b (`0024`): `buscar_adjudicatarios` encuentra y ordena por cuántas
    veces aparece un nombre, nunca por el importe, y no aparta ninguna
    adjudicación por su cifra. Medido el 2026-10-14 (segunda verificación de
    los borrados de la ronda 2), con una sola de estas en su cuerpo: un filtro
    `c.importe_adjudicacion > 0`, que aparta en silencio las adjudicaciones de
    0,00 euros que `0028` admite, dejó la tanda entera en verde; desempatar la
    grafía preferida por `max(importe)`, u ordenar primero por el dinero
    conservando las demás claves, dejaron verdes los 558 tests de búsqueda,
    ficha, lectura, roles y web. Una columna de euros en el resultado sí la ve
    `test_adjudicatarios.py`."""

    def test_su_cuerpo_no_nombra_ningun_importe(self, catalogo):
        for f in catalogo.funcion("buscar_adjudicatarios"):
            encontrado = re.search(r"\bimporte\w*", f.definicion, flags=re.IGNORECASE)
            assert encontrado is None, encontrado.group(0)


class TestElRollupSeUnePorLaClaveDeLaGrafia:
    """`v_concesion_rollup` encuentra el convocante de cada concesión con UNA
    igualdad contra `convocante_grafia.clave_grafia`, que es el índice UNIQUE
    `convocante_grafia_por_triple`. Escrito como tres `IS NOT DISTINCT FROM`
    sobre `nivel1/2/3` da las mismas filas, así que ningún test de
    comportamiento lo distingue (con ese join en `0014`, la tanda entera en
    verde: segunda verificación de los borrados de la ronda 2, 2026-10-14),
    pero el índice deja de servir. Que la codificación de la vista sea la de
    la columna generada lo ve
    `test_vistas_esquema.py::TestLaClaveDelJoinEsLaDeLaColumnaGenerada`."""

    def test_el_join_es_una_igualdad_contra_clave_grafia(self, catalogo):
        definicion = catalogo.vista("v_concesion_rollup")
        assert re.search(
            r"\bJOIN convocante_grafia (\w+) ON [^\n]*= \1\.clave_grafia\b", definicion
        ), definicion


class TestLaBusqueda:
    """P3 (`0018`): el normalizador va a los dos lados, en cada índice y en cada
    función `buscar_*`. Los tests de comportamiento ven el normalizador por
    dentro (`test_busqueda.py::TestElNormalizador`) y el índice de
    `entidad_nombre`, `entidad` y `contrato` por `EXPLAIN`; no los otros tres
    índices ni las otras tres funciones. Medido el 2026-10-13, con los 918 tests
    de búsqueda, adjudicatarios, ficha, lectura, enmascarado, roles, entidades,
    órganos, convocantes y web verdes en cada caso:
    `normalizar_busqueda` `STABLE` en vez de `IMMUTABLE`; el índice de
    `organo_grafia` sin normalizar, o con `'simple'`; el de `concesion` sin su
    `WHERE valid_to IS NULL`; `buscar_convocantes` con la consulta sin
    normalizar, o `VOLATILE`; `buscar_organos` con la columna sin normalizar.
    `buscar_adjudicatarios` (`0024`) entró el 2026-10-14: `VOLATILE` lo ve
    `test_adjudicatarios.py` por `EXPLAIN`, pero `IMMUTABLE` dejaba la tanda
    entera en verde (segunda verificación de los borrados de la ronda 2).

    Los atributos se leen de `pg_proc` (`provolatile`, `proisstrict`, el
    lenguaje), no del texto: un `ALTER FUNCTION ... VOLATILE` posterior no
    reescribe el cuerpo y aquí se ve igual."""

    INDICES = (
        "entidad_nombre_busqueda_idx",
        "entidad_busqueda_idx",
        "convocante_grafia_busqueda_idx",
        "organo_grafia_busqueda_idx",
        "concesion_busqueda_idx",
        "contrato_busqueda_idx",
    )
    #: Sobre tablas versionadas: sólo indexan lo vigente.
    PARCIALES = ("concesion_busqueda_idx", "contrato_busqueda_idx")
    FUNCIONES = (
        "buscar_entidades",
        "buscar_convocantes",
        "buscar_organos",
        "buscar_convocatorias",
        "buscar_adjudicatarios",
    )

    #: Lo que `translate` hace después de `upper()`: cada vocal con tilde o
    #: diéresis, en las dos cajas, a la suya sin marca, y la eñe se queda.
    #: Las minúsculas importan con un `LC_CTYPE` que no sube las letras con
    #: marca; el contenedor de test sí las sube, así que ningún test de
    #: comportamiento ve que falte una (con `ü` quitada, la tanda entera en
    #: verde: segunda verificación de los borrados de la ronda 2, 2026-10-14).
    ACENTOS = dict(zip("ÁÉÍÓÚÜáéíóúüñ", "AEIOUUAEIOUUÑ"))

    def test_el_normalizador_quita_cada_tilde_en_las_dos_cajas_y_deja_la_enye(self, catalogo):
        for f in catalogo.funcion("normalizar_busqueda"):
            pares = re.findall(r"'([^']*)'\s*,\s*'([^']*)'\s*\)", f.definicion)
            assert pares, f.definicion
            desde, hacia = pares[-1]  # los dos últimos argumentos: los de `translate`
            assert len(desde) == len(hacia), (desde, hacia)
            traduce = dict(zip(desde, hacia))
            assert {c: traduce.get(c) for c in self.ACENTOS} == self.ACENTOS, (desde, hacia)
            assert "Ñ" not in traduce, (desde, hacia)

    def test_el_normalizador_es_inmutable_y_estricto(self, catalogo):
        # Inmutable porque va dentro de seis expresiones de índice. Hoy
        # PostgreSQL lo acepta aunque no lo fuera, porque despliega la función
        # SQL antes de comprobarlo; una versión que no se despliegue no.
        for f in catalogo.funcion("normalizar_busqueda"):
            assert (f.volatilidad, f.estricta, f.lenguaje) == ("i", True, "sql"), f

    def test_cada_indice_normaliza(self, catalogo):
        infractores = [i for i in self.INDICES if "normalizar_busqueda(" not in catalogo.indice(i)]
        assert not infractores, _infractores(
            infractores, "índices de búsqueda sin normalizar_busqueda: ninguna consulta casa con ellos"
        )

    def test_cada_indice_es_gin_sobre_spanish(self, catalogo):
        infractores = [
            i
            for i in self.INDICES
            if not re.search(r"\bUSING gin \(to_tsvector\('spanish'::regconfig,", catalogo.indice(i))
        ]
        assert not infractores, _infractores(infractores, "índices de búsqueda que no son gin sobre 'spanish'")

    def test_los_de_tablas_versionadas_son_parciales(self, catalogo):
        infractores = [
            i for i in self.PARCIALES if not re.search(r"\bWHERE \(valid_to IS NULL\)$", catalogo.indice(i))
        ]
        assert not infractores, _infractores(infractores, "índices que indexan versiones cerradas")

    def test_cada_llamada_de_cada_funcion_normaliza(self, catalogo):
        """Cada `to_tsvector` y cada `*to_tsquery` de cada función, no una por
        función: `buscar_entidades` tiene dos ramas, y con la consulta de la
        segunda (`por_nombre`) sin normalizar los 484 tests de búsqueda, ficha,
        lectura, entidades y web siguieron verdes (revisión adversaria de la
        ronda 2 de la poda, 2026-10-14, y repetido el mismo día). La
        configuración se acepta con o sin su `::regconfig`, y el normalizador
        con o sin `public.`."""
        infractores = []
        for funcion in self.FUNCIONES:
            for f in catalogo.funcion(funcion):
                cuerpo = f.definicion
                llamadas = list(
                    re.finditer(
                        r"\b(to_tsvector|(?:plain|phrase|websearch_)?to_tsquery)\s*\(", cuerpo, flags=re.IGNORECASE
                    )
                )
                nombres = {m.group(1).lower() for m in llamadas}
                if "to_tsvector" not in nombres:
                    infractores.append(f"{funcion}: ningún to_tsvector, la columna")
                if not nombres - {"to_tsvector"}:
                    infractores.append(f"{funcion}: ningún to_tsquery, la consulta")
                infractores += [
                    f"{funcion}: {' '.join(cuerpo[m.start() : m.end() + 40].split())}…"
                    for m in llamadas
                    if not re.match(
                        r"\s*'spanish'(?:::\w+)?\s*,\s*(?:public\.)?normalizar_busqueda\s*\(",
                        cuerpo[m.end() :],
                        flags=re.IGNORECASE,
                    )
                ]
        assert not infractores, _infractores(infractores, "llamadas que no pasan por normalizar_busqueda")

    def test_cada_funcion_es_stable_y_sql(self, catalogo):
        # SQL y `STABLE`: el planificador la despliega en la consulta que la
        # llama y sus ramas llegan a sus índices.
        infractores = [
            f"{funcion}: provolatile={f.volatilidad!r}, lenguaje={f.lenguaje!r}"
            for funcion in self.FUNCIONES
            for f in catalogo.funcion(funcion)
            if (f.volatilidad, f.lenguaje) != ("s", "sql")
        ]
        assert not infractores, _infractores(infractores, "funciones de búsqueda que no se despliegan")


class TestElPeriodoSeLeeUnaVez:
    """`0037`: cada vista lee `v_periodo` con una subconsulta escalar, que
    PostgreSQL resuelve una vez por lectura (un InitPlan), y nunca como un
    elemento del `FROM`: ni la relación unida (el `CROSS JOIN v_periodo` de
    `0033` (c)) ni una subconsulta sobre ella en esa posición
    (`CROSS JOIN (SELECT desde, hasta FROM v_periodo) AS q`), que el
    planificador aplana en la misma forma. Unida, el planificador
    despliega `v_periodo` en expresiones de `current_setting(...)` sobre cada
    fila, estima casi ninguna fila de `concesion` y elige un Nested Loop: 11 s
    con el rol del chat en una copia de la demo, más que su
    `statement_timeout` (medido el 2026-10-17). Las dos formas dan las mismas
    filas (`tests/db/test_periodo_rapido.py`), así que ningún test de
    comportamiento vería volver la vieja; el del plan
    (`TestElPlanDeLaConcentracionPorConvocante`) sólo mira una vista.

    `pg_get_viewdef` escribe la subconsulta escalar como
    `( SELECT v_periodo.desde FROM v_periodo)`. Lo que se comprueba: cada
    aparición de la relación (`v_periodo` sin un `.columna` detrás) es el
    `FROM` de una subconsulta así, y esa subconsulta no está donde va un
    elemento del `FROM`. Para saberlo se recorre la definición hacia atrás
    desde su paréntesis, al mismo nivel de paréntesis: si la primera palabra de
    cláusula es `FROM` o un `JOIN` (también tras una coma de la lista del
    `FROM`, o dentro de un paréntesis que agrupa uniones), es una unión; si es
    `SELECT`, `WHERE`, `ON`, `HAVING`… o la subconsulta es un argumento de una
    función (`coalesce((SELECT …), …)`), es una expresión. Las cadenas entre
    comillas no se miran: las definiciones de hoy no llevan palabras de
    cláusula dentro de una."""

    ESCALAR = re.compile(r"\(\s*SELECT\s[^()]*?\bFROM\s+v_periodo\s*\)", flags=re.IGNORECASE)
    RELACION = re.compile(r"\bv_periodo\b(?!\.)")
    #: Las palabras que abren una cláusula; `FROM` y `JOIN` ponen lo que sigue en el FROM.
    CLAUSULAS = frozenset({"SELECT", "FROM", "JOIN", "WHERE", "ON", "USING", "GROUP", "HAVING",
                           "ORDER", "LIMIT", "OFFSET", "WINDOW", "UNION", "INTERSECT", "EXCEPT",
                           "VALUES", "RETURNING", "WITH", "LATERAL"})

    @classmethod
    def _en_el_from(cls, definicion: str, abre: int) -> bool:
        """`True` si el paréntesis de `definicion[abre]` abre un elemento del FROM."""
        i, nivel = abre - 1, 0
        while i >= 0:
            c = definicion[i]
            if c == ")":
                nivel += 1
            elif c == "(":
                if nivel:
                    nivel -= 1
                else:
                    # Un paréntesis que abre algo que nos contiene: tras un nombre es una
                    # llamada a una función (una expresión); si no, agrupa (uniones, una
                    # expresión) y se sigue mirando hacia fuera.
                    previa = re.search(r"(\w+)\s*$", definicion[:i])
                    if previa and previa.group(1).upper() not in cls.CLAUSULAS:
                        return False
            elif nivel == 0 and (c.isalnum() or c == "_"):
                inicio = i
                while inicio > 0 and (definicion[inicio - 1].isalnum() or definicion[inicio - 1] == "_"):
                    inicio -= 1
                palabra = definicion[inicio:i + 1].upper()
                if palabra in cls.CLAUSULAS:
                    return palabra in ("FROM", "JOIN", "LATERAL")
                i = inicio
            i -= 1
        return False

    @classmethod
    def _uniones(cls, definicion: str) -> list[int]:
        """Dónde lee `definicion` a `v_periodo` como un elemento del FROM: la relación
        fuera de una subconsulta `(SELECT … FROM v_periodo)`, o una subconsulta así en el
        FROM. Vacía si sólo la lee con subconsultas escalares."""
        escalares = {}
        for m in cls.ESCALAR.finditer(definicion):
            # La posición del `v_periodo` de cada `FROM v_periodo)`: el último de la
            # subconsulta, porque los de antes son `v_periodo.columna`.
            escalares[m.start() + m.group(0).rindex("v_periodo")] = m.start()
        return [
            m.start() for m in cls.RELACION.finditer(definicion)
            if m.start() not in escalares or cls._en_el_from(definicion, escalares[m.start()])
        ]

    def _lectoras(self, catalogo: Catalogo) -> dict[str, str]:
        return {
            vista: definicion
            for vista, definicion in sorted(catalogo.vistas.items())
            if vista != "v_periodo" and self.RELACION.search(definicion)
        }

    def test_las_doce_metricas_y_la_cobertura_leen_el_periodo(self, catalogo):
        # Sin esto, la regla de abajo pasaría en una base en la que nadie lee
        # `v_periodo`.
        assert set(self._lectoras(catalogo)) >= {
            *catalogo.metricas(), "v_cobertura", "v_cobertura_paginas"}

    @pytest.mark.parametrize("definicion", (
        # Revisión adversaria (2026-10-18): una subconsulta en el FROM se aplana y vuelve
        # la forma lenta, aunque se escriba con SELECT.
        "SELECT x FROM concesion CROSS JOIN ( SELECT v_periodo.desde, v_periodo.hasta"
        " FROM v_periodo) q WHERE x >= q.desde",
        "SELECT x FROM concesion c, ( SELECT v_periodo.desde FROM v_periodo) q",
        "SELECT x FROM (concesion c CROSS JOIN ( SELECT v_periodo.desde FROM v_periodo) q)",
        "SELECT x FROM concesion c JOIN ( SELECT v_periodo.desde FROM v_periodo)"
        " unnamed_subquery ON true",
        "SELECT x FROM ( SELECT v_periodo.desde FROM v_periodo) q",
        "SELECT x FROM (( SELECT v_periodo.desde FROM v_periodo) q CROSS JOIN concesion c)",
        "SELECT x FROM concesion CROSS JOIN v_periodo p",
        "SELECT x FROM concesion, v_periodo",
    ))
    def test_la_regla_ve_una_union(self, definicion):
        assert self._uniones(definicion)

    @pytest.mark.parametrize("definicion", (
        "SELECT x FROM concesion WHERE f >= COALESCE(( SELECT v_periodo.desde FROM v_periodo),"
        " '-infinity'::date)",
        "SELECT ( SELECT v_periodo.desde FROM v_periodo) AS desde, x FROM concesion",
        "SELECT x, ( SELECT v_periodo.hasta FROM v_periodo) AS hasta FROM concesion",
        "SELECT x FROM concesion WHERE (( SELECT v_periodo.desde IS NULL AND v_periodo.hasta"
        " IS NULL FROM v_periodo) OR documento_id IN ( SELECT f.documento_id FROM"
        " v_anuncio_publicado f WHERE f.fecha >= COALESCE(( SELECT v_periodo.desde FROM"
        " v_periodo), '-infinity'::date)))",
        "SELECT x FROM a JOIN b ON b.f >= ( SELECT v_periodo.desde FROM v_periodo)",
        # Un argumento de una función del FROM sigue siendo una expresión: un InitPlan.
        "SELECT x FROM generate_series(( SELECT v_periodo.desde FROM v_periodo), now(),"
        " '1 day') g",
    ))
    def test_la_regla_deja_una_subconsulta_escalar(self, definicion):
        assert self._uniones(definicion) == []

    def test_ninguna_vista_une_v_periodo(self, catalogo):
        infractores = []
        for vista, definicion in self._lectoras(catalogo).items():
            sueltas = self._uniones(definicion)
            if sueltas:
                trozo = " ".join(definicion[max(0, sueltas[0] - 40) : sueltas[0] + 30].split())
                infractores.append(f"{vista}: {len(sueltas)} en el FROM, no en una subconsulta escalar (…{trozo}…)")
        assert not infractores, _infractores(
            infractores, "vistas que unen `v_periodo` en vez de leerla con `(SELECT ... FROM v_periodo)`"
        )
