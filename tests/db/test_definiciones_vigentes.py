"""Reglas sobre el esquema VIGENTE, leídas en la última definición de cada objeto.

**Por qué existe.** Las ataduras de texto de cada migración (los antiguos
`tests/db/*_texto.py`) leían un fichero numerado: "`0019` no define cobertura",
"`0025` lleva `upper()`". Con las 31 congeladas
(`tests/db/test_migraciones_congeladas.py`), cualquier cosa que esas ataduras
pudieran ver en su fichero ya la ve la huella; lo que todavía vale es la
REGLA, y la regla es sobre lo que corre hoy. Así que aquí cada una se lee en la
**última** migración que define el objeto -- `ultima_que_define_vista`,
`ultima_que_define_funcion` y sus `cuerpo_de_*`
(`tests/apoyo/migracion_texto.py`), y `_ultima_sentencia_de_indice` para los
índices --: la migración que redefina una de estas vistas, funciones o índices
pasa por aquí sin que nadie toque este fichero.

**Qué entra aquí.** Las reglas de P7 (§2.1 punto 3 del diseño) y de P7b
(`upper(nif_adjudicatario)`), y el `COLLATE "C"` de `buscar_adjudicatarios`,
por decisión del dueño (2026-10-13). El resto entró porque, mutada su última
definición, ningún test de comportamiento de su área se puso rojo; cada clase
dice qué mutación fue. Lo que un test de comportamiento ya ve no se repite
aquí: `test_vistas.py`, `test_metricas.py`, `test_busqueda.py` y
`test_adjudicatarios.py` lo atan sobre una base de verdad.

Se lee el SQL sin comentarios: las cabeceras de las migraciones nombran a
propósito lo que descartan. Cada test junta todos los infractores en un solo
mensaje. Sin base de datos: no lleva `db`.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.apoyo.migracion_texto import (
    NOMBRE_DE_OBJETO,
    RAIZ,
    cuerpo_de_funcion,
    cuerpo_de_vista,
    sin_comentarios,
    ultima_que_define_funcion,
    ultima_que_define_vista,
)
from tests.apoyo.p7 import PROHIBIDOS

MIGRACIONES = RAIZ / "migraciones"

#: Hoy son nueve: las siete de `0019`, `v_metrica_procedimiento` (`0026`) y
#: `v_metrica_ruta` (`0027`). Una métrica nueva sube la cuenta a propósito.
CUANTAS_METRICAS = 9

#: Una cuota de lo que falta, en su forma general.
FILTER_SOBRE_UN_NULO = r"FILTER\s*\(\s*WHERE[^)]*\bIS\s+NULL\b"


def _texto(camino: Path) -> str:
    return camino.read_text(encoding="utf-8")


def _metricas() -> list[str]:
    """Toda vista `v_metrica_*` que alguna migración crea, sin comentarios."""
    nombres = set()
    for sql in sorted(MIGRACIONES.glob("*.sql")):
        nombres |= set(
            re.findall(
                r'\bCREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(?:"?public"?\s*\.\s*)?"?(v_metrica_\w+)',
                sin_comentarios(_texto(sql)),
                flags=re.IGNORECASE,
            )
        )
    return sorted(nombres)


def _vigente(vista: str) -> tuple[str, str]:
    """`(fichero, cuerpo)` de la última definición de `vista`."""
    camino = ultima_que_define_vista(vista)
    return camino.name, cuerpo_de_vista(_texto(camino), vista)


def _funcion_vigente(funcion: str) -> tuple[str, str, str]:
    """`(fichero, cabecera, cuerpo)` de la última definición de `funcion`: la
    cabecera es la sentencia sin el cuerpo `$$ ... $$`, así que lleva los
    atributos (`LANGUAGE`, `STABLE`...) se escriban antes o después de él."""
    camino = ultima_que_define_funcion(funcion)
    limpio = sin_comentarios(_texto(camino))
    marca = re.search(
        r"CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\s+" + NOMBRE_DE_OBJETO.format(re.escape(funcion)),
        limpio,
        re.IGNORECASE,
    )
    apertura = limpio.index("$$", marca.end())
    cierre = limpio.index("$$", apertura + 2)
    fin = limpio.find(";", cierre + 2)
    cabecera = limpio[marca.start() : apertura] + limpio[cierre + 2 : fin]
    return camino.name, " ".join(cabecera.split()), cuerpo_de_funcion(_texto(camino), funcion)


def _ultima_sentencia_de_indice(indice: str) -> tuple[str, str]:
    """`(fichero, sentencia)` del último `CREATE INDEX <indice> ...;`.

    Falla si ninguna migración lo crea, como `ultima_que_define_vista`: su
    desaparición es un rojo, no un motivo para saltarse la regla."""
    marca = re.compile(
        r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?"
        + NOMBRE_DE_OBJETO.format(re.escape(indice))
        + r"[^;]*;",
        re.IGNORECASE,
    )
    encontradas = [
        (sql.name, m.group(0))
        for sql in sorted(MIGRACIONES.glob("*.sql"))
        for m in marca.finditer(sin_comentarios(_texto(sql)))
    ]
    assert encontradas, f"ninguna migración de migraciones/ crea el índice {indice!r}"
    return encontradas[-1]


def _plano(sql: str) -> str:
    """Blancos colapsados, y ninguno junto a un paréntesis por dentro."""
    plano = " ".join(sql.split())
    return re.sub(r"\s+\)", ")", re.sub(r"\(\s+", "(", plano)).strip()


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
    2026-10-13)."""

    def test_son_nueve(self):
        assert len(_metricas()) == CUANTAS_METRICAS, _metricas()

    def _vistas(self) -> list[str]:
        return [*_metricas(), "v_ruta_convocatoria"]

    def test_ningun_predicado_de_cobertura(self):
        infractores = []
        for vista in self._vistas():
            fichero, cuerpo = _vigente(vista)
            for nombre, patron in PROHIBIDOS.items():
                encontrado = re.search(patron, cuerpo, flags=re.IGNORECASE)
                if encontrado:
                    infractores.append(f"{vista} ({fichero}): {nombre} ({encontrado.group(0)!r})")
        assert not infractores, _infractores(
            infractores, "cifras que son de `v_cobertura`, dentro de una métrica"
        )

    def test_ningun_filter_sobre_un_nulo(self):
        infractores = [
            f"{vista} ({fichero})"
            for vista in self._vistas()
            for fichero, cuerpo in [_vigente(vista)]
            if re.search(FILTER_SOBRE_UN_NULO, cuerpo, flags=re.IGNORECASE)
        ]
        assert not infractores, _infractores(
            infractores, "`FILTER (WHERE ... IS NULL)` es una cuota de lo que falta"
        )

    def test_cada_rama_empieza_por_su_libro(self):
        infractores = []
        for vista in _metricas():
            fichero, cuerpo = _vigente(vista)
            ramas = re.split(r"\bUNION\s+ALL\b", cuerpo, flags=re.IGNORECASE)
            if not re.match(
                r"\s*(\([^)]*\)\s*)?AS\s+SELECT\s+'(concesiones|contratos)'(::text)?\s+AS\s+libro\s*,",
                ramas[0],
                flags=re.IGNORECASE,
            ):
                infractores.append(f"{vista} ({fichero}): no selecciona `libro` primero")
            for i, rama in enumerate(ramas[1:], start=2):
                if not re.match(
                    r"\s*SELECT\s+'(concesiones|contratos)'(::text)?\s*(AS\s+libro\s*)?,",
                    rama,
                    flags=re.IGNORECASE,
                ):
                    infractores.append(f"{vista} ({fichero}): la rama {i} no empieza por su libro")
        assert not infractores, _infractores(infractores, "métricas sin `libro` delante")


class TestElNifDelAdjudicatarioVaEnMayusculas:
    """P7b (`0025`, y `0029` después): una métrica lee el NIF del adjudicatario
    como `upper(nif_adjudicatario)`, la identidad de la ficha y de
    `buscar_adjudicatarios`. Uno desnudo separa `b12345678` de `B12345678`."""

    def test_ningun_nif_adjudicatario_sin_upper(self):
        infractores = []
        for vista in _metricas():
            fichero, cuerpo = _vigente(vista)
            desnudos = re.findall(r"(?<!upper\()\bnif_adjudicatario\b", cuerpo)
            if desnudos:
                infractores.append(f"{vista} ({fichero}): {len(desnudos)} sin upper()")
        assert not infractores, _infractores(infractores, "`nif_adjudicatario` sin `upper()`")


class TestElDesempatePorPuntoDeCodigo:
    """El contenedor de test usa la colación por defecto del sistema, que ya
    ordena byte a byte: ningún test en tiempo de ejecución puede ver la
    diferencia entre llevar `COLLATE "C"` y no llevarlo, así que se ata al
    TEXTO de la definición vigente en vez de al comportamiento.

    El representante de un lote (`v_adjudicacion`, `0029`) va por lo mismo:
    pedir la clave MÁS ALTA lo ve `test_vistas.py`, pero sin el `COLLATE "C"`
    los 880 tests de vistas, métricas, ficha, roles y web siguieron verdes
    (medido el 2026-10-13)."""

    def _buscar_adjudicatarios(self) -> tuple[str, str]:
        fichero, _, cuerpo = _funcion_vigente("buscar_adjudicatarios")
        return fichero, " ".join(cuerpo.split())

    def test_la_grafia_preferida_desempata_con_collate_c(self):
        fichero, cuerpo = self._buscar_adjudicatarios()
        assert 'adjudicatario_raw COLLATE "C"' in cuerpo, fichero

    def test_el_orden_final_desempata_el_nombre_con_collate_c(self):
        fichero, cuerpo = self._buscar_adjudicatarios()
        assert 'r.nombre COLLATE "C"' in cuerpo, fichero

    def test_el_representante_del_lote_es_la_clave_mas_baja_en_c(self):
        fichero, cuerpo = _vigente("v_adjudicacion")
        assert re.search(
            r"row_number\(\)\s*OVER\s*\(\s*\w+\s+ORDER\s+BY\s+clave_adjudicatario\([^)]*\)"
            r"\s+COLLATE\s+\"C\"\s*\)\s*=\s*1\s+AS\s+representa_al_lote\b",
            _plano(cuerpo),
            flags=re.IGNORECASE,
        ), f"`representa_al_lote` ({fichero}) no es la clave más baja en `COLLATE \"C\"`"


class TestLaMascaraSeEscribeUnaVez:
    """`v_adjudicacion` es la definición ÚNICA del predicado de la máscara
    (`tests/dominio/test_mascara.py` ata su patrón a `MASCARA`): las demás
    columnas leen `adjudicatario_sin_clave`. Con `lote_sin_clave` reescrito como
    `bool_and(nif_adjudicatario IS NULL OR nif_adjudicatario LIKE '%*%')`, el
    mismo resultado por otra copia, `test_mascara.py` y los 880 tests de
    vistas, métricas, ficha, roles y web siguieron verdes (medido el
    2026-10-13): dos copias se comportan igual hasta el día exacto en que
    divergen."""

    def test_un_solo_like_en_v_adjudicacion(self):
        fichero, cuerpo = _vigente("v_adjudicacion")
        likes = re.findall(r"\bLIKE\b", cuerpo, flags=re.IGNORECASE)
        assert len(likes) == 1, (
            f"`v_adjudicacion` ({fichero}) escribe {len(likes)} `LIKE`: el predicado de "
            f"la máscara va una vez, en `adjudicatario_sin_clave`"
        )


class TestLasFilasPorContratoVigente:
    """Desde `0029` el dinero y los lotes de `v_cobertura` cuentan una vez por
    lote, pero tres filas siguen contando FILAS vigentes: cada adjudicatario de
    un lote marco es su propio contrato. Dos de las tres las ve `test_vistas.py`;
    con `comprador sin fila en organo` contando lotes, los 880 tests de vistas,
    métricas, ficha, roles y web siguieron verdes (medido el 2026-10-13)."""

    FIGURAS = ("adjudicatario sin clave", "comprador sin fila en organo", "contrato sin comprador")

    def test_cuentan_filas_y_no_lotes(self):
        fichero, cuerpo = _vigente("v_cobertura")
        filas = {
            m.group(1): rama
            for rama in re.split(r"\bUNION\s+ALL\b", cuerpo)
            for m in [re.search(r"SELECT\s+'contratos',\s*'([^']*)'", rama)]
            if m
        }
        infractores = []
        for figura in self.FIGURAS:
            if figura not in filas:
                infractores.append(f"{figura}: no está")
            elif "'contratos vigentes'" not in filas[figura] or "representa_al_lote" in filas[figura]:
                infractores.append(f"{figura}: ya no cuenta filas vigentes")
        assert not infractores, _infractores(infractores, f"v_cobertura ({fichero})")


def _subconsultas_l0(cuerpo: str) -> list[str]:
    """Cada `(SELECT ...) AS l0` que sigue a un `FROM`, del paréntesis de
    apertura al de cierre. Se cuentan paréntesis: la subconsulta lleva otra
    dentro (`AS r`) y un corte por expresión regular se quedaría en su primer
    `)`."""
    encontradas = []
    for marca in re.finditer(r"FROM\s*\(", cuerpo):
        apertura = marca.end() - 1
        profundidad = 0
        for pos in range(apertura, len(cuerpo)):
            if cuerpo[pos] == "(":
                profundidad += 1
            elif cuerpo[pos] == ")":
                profundidad -= 1
                if profundidad == 0:
                    break
        else:
            raise AssertionError(f"un `FROM (` en la posición {apertura} no se cierra")
        if re.match(r"\s+AS\s+l0\b", cuerpo[pos + 1 :]):
            encontradas.append(cuerpo[apertura : pos + 1])
    return encontradas


class TestLosDescartesDeL0LeenElRecorteVigente:
    """Las dos filas `descartes de L0` de `v_cobertura` (S8b, `0023`) cuentan la
    última observación de cada página del recorte vigente: son la segunda copia
    de la regla de `db/paginas_redactadas.py::_recorte_vigente`, cuyo lado Python
    ata `test_paginas_redactadas.py::TestElDesempateDelRecorteVigente`. Las dos
    copias desempatan igual, `fetched_at DESC, id DESC`, en los dos pasos.

    **Por qué aquí** (revisión adversaria de la ronda 2 de la poda, 2026-10-14):
    con `p.fetched_at DESC, p.id DESC` cambiado por `p.id ASC` en las dos
    subconsultas de `0031`, los 443 tests de vistas, páginas, cobertura, conteos,
    barrido y BDD siguieron verdes. La atadura vieja leía `0023`, que ya fija la
    huella; la que importa es la de la definición que corre."""

    DESEMPATE = "fetched_at DESC, id DESC"

    def test_cada_paso_de_cada_subconsulta_desempata_como_python(self):
        fichero, cuerpo = _vigente("v_cobertura")
        subconsultas = _subconsultas_l0(cuerpo)
        assert len(subconsultas) == 2, (
            f"`v_cobertura` ({fichero}) tiene {len(subconsultas)} subconsultas `AS l0`; "
            f"las dos filas `descartes de L0` leen una cada una"
        )
        infractores = []
        for i, subconsulta in enumerate(subconsultas, 1):
            ordenes = re.findall(r"ORDER\s+BY\s+([^)]*)\)", subconsulta, flags=re.IGNORECASE)
            if len(ordenes) != 2:
                infractores.append(f"subconsulta {i}: {len(ordenes)} ORDER BY, se esperan los dos pasos")
            infractores += [
                f"subconsulta {i}: ORDER BY {' '.join(orden.split())}"
                for orden in ordenes
                if not " ".join(orden.replace("p.", "").split()).endswith(self.DESEMPATE)
            ]
        assert not infractores, _infractores(
            infractores, f"v_cobertura ({fichero}) no desempata con `{self.DESEMPATE}`"
        )


def _vistas() -> list[str]:
    """Toda vista que alguna migración crea, sin comentarios."""
    nombres = set()
    for sql in sorted(MIGRACIONES.glob("*.sql")):
        nombres |= {
            n.lower()
            for n in re.findall(
                r'\bCREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+(?:"?public"?\s*\.\s*)?"?(v_\w+)',
                sin_comentarios(_texto(sql)),
                flags=re.IGNORECASE,
            )
        }
    return sorted(nombres)


class TestElLoteCompartidoNoSeLeePorUnNulo:
    """`0029` (S9c): un lote compartido se escribe como tal,
    `adjudicatarios_del_lote > 1`, y nunca como `importe_propio IS NULL`. Hoy las
    dos formas dan lo mismo sólo porque la columna del importe es `NOT NULL`, así
    que ningún test de comportamiento puede distinguirlas: con
    `sum(CASE WHEN importe_propio IS NULL THEN importe_lote END)` en
    `v_metrica_solapamiento`, los 172 tests de vistas, métricas y su esquema
    siguieron verdes (revisión adversaria de la ronda 2 de la poda,
    2026-10-14). La forma `FILTER (WHERE importe_propio IS NULL)` ya la caza
    `TestNingunaMetricaDefineCobertura`, de rebote; ésta, en cualquier forma y en
    cualquier vista."""

    def test_ninguna_vista_pregunta_si_importe_propio_es_nulo(self):
        infractores = [
            f"{vista} ({fichero})"
            for vista in _vistas()
            for fichero, cuerpo in [_vigente(vista)]
            if re.search(r"\bimporte_propio\s+IS\s+(?:NOT\s+)?NULL\b", cuerpo, flags=re.IGNORECASE)
        ]
        assert not infractores, _infractores(
            infractores,
            "vistas que leen un lote compartido por `importe_propio IS NULL`: se escribe "
            "`adjudicatarios_del_lote > 1`",
        )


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
    normalizar, o `VOLATILE`; `buscar_organos` con la columna sin normalizar."""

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
    FUNCIONES = ("buscar_entidades", "buscar_convocantes", "buscar_organos", "buscar_convocatorias")

    def test_el_normalizador_es_inmutable_y_estricto(self):
        # Inmutable porque va dentro de seis expresiones de índice. Hoy
        # PostgreSQL lo acepta aunque no lo fuera, porque despliega la función
        # SQL antes de comprobarlo; una versión que no se despliegue no.
        fichero, cabecera, _ = _funcion_vigente("normalizar_busqueda")
        faltan = [a for a in ("IMMUTABLE", "STRICT", "LANGUAGE SQL") if a not in cabecera.upper()]
        assert not faltan, f"normalizar_busqueda ({fichero}) no es {faltan}"

    def test_cada_indice_normaliza(self):
        infractores = [
            f"{indice} ({fichero})"
            for indice in self.INDICES
            for fichero, sentencia in [_ultima_sentencia_de_indice(indice)]
            if "normalizar_busqueda(" not in sentencia
        ]
        assert not infractores, _infractores(
            infractores, "índices de búsqueda sin normalizar_busqueda: ninguna consulta casa con ellos"
        )

    def test_cada_indice_es_gin_sobre_spanish(self):
        infractores = [
            f"{indice} ({fichero})"
            for indice in self.INDICES
            for fichero, sentencia in [_ultima_sentencia_de_indice(indice)]
            if not re.search(r"USING\s+gin", sentencia, re.IGNORECASE)
            or "to_tsvector('spanish'," not in sentencia
        ]
        assert not infractores, _infractores(infractores, "índices de búsqueda que no son gin sobre 'spanish'")

    def test_los_de_tablas_versionadas_son_parciales(self):
        infractores = [
            f"{indice} ({fichero})"
            for indice in self.PARCIALES
            for fichero, sentencia in [_ultima_sentencia_de_indice(indice)]
            if not re.search(r"WHERE\s+valid_to\s+IS\s+NULL", sentencia, re.IGNORECASE)
        ]
        assert not infractores, _infractores(infractores, "índices que indexan versiones cerradas")

    def test_cada_llamada_de_cada_funcion_normaliza(self):
        """Cada `to_tsvector` y cada `*to_tsquery` de cada función, no una por
        función: `buscar_entidades` tiene dos ramas, y con la consulta de
        `por_nombre` sin normalizar los 500 tests de búsqueda, ficha, lectura,
        entidades y web siguieron verdes, y la versión anterior de este test
        también (revisión adversaria de la ronda 2 de la poda, 2026-10-14)."""
        infractores = []
        for funcion in self.FUNCIONES:
            fichero, _, cuerpo = _funcion_vigente(funcion)
            llamadas = list(
                re.finditer(
                    r"\b(to_tsvector|(?:plain|phrase|websearch_)?to_tsquery)\s*\(", cuerpo, flags=re.IGNORECASE
                )
            )
            nombres = {m.group(1).lower() for m in llamadas}
            if "to_tsvector" not in nombres:
                infractores.append(f"{funcion} ({fichero}): ningún to_tsvector, la columna")
            if not nombres - {"to_tsvector"}:
                infractores.append(f"{funcion} ({fichero}): ningún to_tsquery, la consulta")
            infractores += [
                f"{funcion} ({fichero}): {' '.join(cuerpo[m.start() : m.end() + 40].split())}…"
                for m in llamadas
                if not re.match(r"\s*'spanish'\s*,\s*normalizar_busqueda\s*\(", cuerpo[m.end() :])
            ]
        assert not infractores, _infractores(infractores, "llamadas que no pasan por normalizar_busqueda")

    def test_cada_funcion_es_stable_y_sql(self):
        # SQL y `STABLE`: el planificador la despliega en la consulta que la
        # llama y sus ramas llegan a sus índices.
        infractores = []
        for funcion in self.FUNCIONES:
            fichero, cabecera, _ = _funcion_vigente(funcion)
            faltan = [a for a in ("STABLE", "LANGUAGE SQL") if a not in cabecera.upper()]
            if faltan:
                infractores.append(f"{funcion} ({fichero}): sin {faltan}")
        assert not infractores, _infractores(infractores, "funciones de búsqueda que no se despliegan")
