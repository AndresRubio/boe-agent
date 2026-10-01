"""Tests de `boe_agent.dominio.mascara`: el carácter de máscara de BDNS y sus dos
predicados derivados.

Tres tandas de tests, cada una defendiendo una pieza distinta de "esto no
puede volver a separarse":

- `TestPredicados`: los predicados hacen lo que dicen, sobre valores
  sueltos -- offline, sin fixture ni base de datos.
- `TestElPatronDeLaMigracionNoSeMueveSinElCodigo`: el texto de las
  `CHECK ... NOT LIKE '%*%'` del esquema se lee y se compara contra
  `MASCARA`, en vez de asumir que el esquema sigue diciendo lo que decía
  la última vez que alguien lo leyó a mano. Es la pieza que el Critical
  original no tenía: el esquema y el predicado que dice espejarlo,
  contrastados por texto, no por memoria. Son seis: las cuatro de
  `migraciones/0007_l1_concesiones.sql` y las dos que la unidad 5 añade
  sobre las tablas de nombres en `migraciones/0008_entidades.sql`. Y un
  test más que barre las migraciones para que esa lista de seis no pueda
  quedarse corta sola.
- `TestLasTresImportacionesComparten`: `fuentes/bdns.py`,
  `parseo/concesiones.py` y `db/concesiones_versionadas.py` tienen que ser, literalmente, la
  misma función -- no una copia que hoy calcula lo mismo. Compara
  identidad de objeto (`is`), no comportamiento: dos funciones que hacen
  lo mismo hoy pueden divergir mañana sin que ningún test de
  comportamiento lo vea venir hasta que alguien construya el valor exacto
  donde difieren, que es como se abrió el Critical la primera vez.
"""

import re

import pytest

from boe_agent.dominio import mascara
from boe_agent.dominio.mascara import MASCARA, contiene_mascara, es_mascara_inicial
from tests.apoyo.migracion_texto import (
    RAIZ,
    SIN_NOMBRE,
    constraints_que_mencionan,
    cuerpo_de_constraint,
    cuerpo_de_funcion,
    cuerpo_de_vista,
    ultima_que_define,
    ultima_que_define_funcion,
    ultima_que_define_vista,
)

#: El contraejemplo exacto de la revisión que abrió esta unidad (C-1): una
#: organización cuyo nombre lleva un asterisco que no está al principio.
#: Pasaba el filtro de alcance (que sólo miraba el prefijo) y la base lo
#: rechazaba -- el hueco entre los dos predicados, hecho valor concreto.
ORG_CON_ASTERISCO = "J44511038 ASOCIACION ESTRELLA * DEL MAR"
PERSONA_ENMASCARADA = "***7919** PERSONA SINTETICA 001"


class TestPredicados:
    @pytest.mark.parametrize(
        "valor,esperado",
        [
            (PERSONA_ENMASCARADA, True),
            ("  " + PERSONA_ENMASCARADA, True),  # espacio delante: no la esconde
            ("* EMPIEZA POR ASTERISCO", True),
            ("J44511038 UNA ORGANIZACION SL", False),
            (ORG_CON_ASTERISCO, False),  # el asterisco no está al principio
            ("TERMINA EN ASTERISCO *", False),
        ],
    )
    def test_es_mascara_inicial(self, valor, esperado):
        assert es_mascara_inicial(valor) is esperado

    @pytest.mark.parametrize(
        "valor,esperado",
        [
            (PERSONA_ENMASCARADA, True),
            (ORG_CON_ASTERISCO, True),
            ("TERMINA EN ASTERISCO *", True),
            ("J44511038 UNA ORGANIZACION SL", False),
            ("", False),
        ],
    )
    def test_contiene_mascara(self, valor, esperado):
        assert contiene_mascara(valor) is esperado

    def test_inicial_implica_contiene_pero_no_al_reves(self):
        """El prefijo es un caso particular de "en cualquier posición":
        toda cadena enmascarada al principio también la contiene. Lo
        contrario es falso -- `ORG_CON_ASTERISCO` es la prueba -- y esa
        asimetría es exactamente la que separa "persona física" de
        "fila inescribible" en los tres llamantes."""
        assert es_mascara_inicial(PERSONA_ENMASCARADA)
        assert contiene_mascara(PERSONA_ENMASCARADA)

        assert not es_mascara_inicial(ORG_CON_ASTERISCO)
        assert contiene_mascara(ORG_CON_ASTERISCO)


#: Todas las CHECK del esquema que dicen espejar `MASCARA`, con el fichero
#: en el que vive cada una.
#:
#: Las cuatro de `0007` son las de `db/concesiones_versionadas.py::
#: RESTRICCIONES_ESPEJADAS_EN_PYTHON`. Las dos de `0008` son la guarda
#: duplicada a propósito sobre las dos **tablas de nombres** de la unidad
#: 5: un nombre enmascarado que llegue a `entidad.nombre_preferido` o a
#: `entidad_nombre.nombre_raw` es una persona física que la fuente decidió
#: ocultar, y eso sigue siendo absoluto.
#:
#: La tarea 1 de la unidad 5 dejó dicho en `tests/dominio/test_nif.py` que no
#: podía tener esta tanda porque no creaba ninguna migración contra la que
#: contrastar. `0008` es esa migración, y dejarla fuera de aquí habría
#: reabierto exactamente el hueco que esta clase existe para cerrar: la
#: constante y la CHECK pueden separarse el día que alguien toque una de
#: las dos, que es literalmente como nació el Critical de la máscara.
_CONSTRAINTS_DE_MASCARA = (
    ("0007_l1_concesiones.sql", "concesion_beneficiario_no_enmascarado"),
    ("0007_l1_concesiones.sql", "concesion_nif_beneficiario_no_enmascarado"),
    ("0007_l1_concesiones.sql", "cuarentena_detalle_no_enmascarado"),
    ("0007_l1_concesiones.sql", "cuarentena_parcial_no_enmascarado"),
    ("0008_entidades.sql", "entidad_nombre_preferido_no_enmascarado"),
    ("0008_entidades.sql", "entidad_nombre_raw_no_enmascarado"),
)

#: Las vistas del esquema que MIRAN la máscara en vez de rechazarla. Una
#: CHECK dice "esta fila no se escribe"; una vista dice "esta fila va
#: marcada", y las dos son la misma regla escrita con la polaridad
#: contraria -- por eso viajan en dos listas y no en una: el cuerpo de una
#: vista no se recorta como el de una restricción, y el patrón que se
#: busca es `LIKE` y no `NOT LIKE`. Lo que sí comparten es el patrón, y es
#: lo único que se compara contra `MASCARA`.
#:
#: `v_adjudicacion.adjudicatario_sin_clave` es hoy la única, y es la
#: definición ÚNICA del predicado: `v_cobertura` lee esa columna en vez de
#: repetir el `LIKE`, que es la duplicación que este fichero existe para
#: impedir.
_VISTAS_DE_MASCARA = (("0014_vistas.sql", "v_adjudicacion"),)

#: Las funciones del esquema que MIRAN la máscara para clasificar una
#: fila -- ni la rechazan (una CHECK) ni la marcan (una vista): deciden
#: qué forma devolver. `buscar_adjudicatarios` (P3b, `0024`, 2026-09-24)
#: es la primera: un `nif_adjudicatario` que casa `NOT LIKE '%*%'` es un
#: NIF completo, uno que no casa es una máscara, y las dos clases de fila
#: salen con una forma distinta (§2.1 del diseño de la unidad). El patrón
#: sigue siendo el mismo `MASCARA` que rechaza una CHECK y marca una
#: vista -- es la tercera polaridad de la misma regla, no una nueva.
#:
#: `clave_adjudicatario` (S9c, `0029`, 2026-10-01) es la segunda: un NIF que
#: casa `LIKE '%*%'` no es un NIF (DS9c-4) y la clave cae al nombre. Es la
#: clave del grano de `contrato`, así que estrechar su patrón dejaría que una
#: máscara identificara a dos personas como una.
_FUNCIONES_DE_MASCARA = (
    ("0024_buscar_adjudicatarios.sql", "buscar_adjudicatarios"),
    ("0029_varios_adjudicatarios.sql", "clave_adjudicatario"),
)


def _patron_not_like(sql: str, constraint: str) -> str:
    """El patrón literal de la primera `NOT LIKE '...'` del cuerpo de esa
    restricción.

    Ronda de arreglo 1 (m6): el cuerpo lo recorta
    `tests/migracion_texto.cuerpo_de_constraint`, que quita los
    comentarios. Antes esta función tomaba los 300 caracteres siguientes a
    la marca sobre el texto crudo, y se salvaba sólo por cómo estaban
    maquetados los comentarios de `0007` -- las citas de `NOT LIKE '*%'`
    van ANTES de la línea `CONSTRAINT`, no entre ella y su `CHECK`. Una
    guarda que depende de dónde alguien ponga un comentario no es una
    guarda."""
    coincidencia = re.search(
        r"NOT LIKE\s*'([^']*)'", cuerpo_de_constraint(sql, constraint)
    )
    if not coincidencia:
        raise AssertionError(
            f"la restricción {constraint!r} no lleva ningún 'NOT LIKE': el "
            f"espejo de la máscara no puede comprobarse contra ella"
        )
    return coincidencia.group(1)


class TestElPatronDeLaMigracionNoSeMueveSinElCodigo:
    """La pieza que el Critical original no tenía: el predicado del
    espejo, contrastado contra el TEXTO de la CHECK que dice espejar --
    una migración aplicada no se puede editar (el runner verifica su
    checksum), pero nada impide que la siguiente reabra el mismo hueco
    ensanchando o estrechando el patrón de una de estas CHECK sin tocar
    `MASCARA`/`contiene_mascara`. Si eso pasara, esta clase es la que se
    pone roja -- no una memoria de "la última vez que miré el fichero
    decía `%*%`".

    Cuando esta clase se escribió, la única migración con CHECK de
    máscara era `0007`; hoy son dos, y el mecanismo es el mismo para las
    dos. Por eso el fichero viaja dentro del parámetro en vez de estar
    fijado en el ayudante: añadir una CHECK de máscara en una migración
    futura es añadir una línea a `_CONSTRAINTS_DE_MASCARA`, no reescribir
    esto.

    No corre contra una Postgres real: lee el `.sql` como texto, igual que
    ya hacen `test_parseo_concesiones.py::TestColumnasDeDominioCoincidenConLaMigracion`
    y compañía. `TestElEspejoCoincideConElEsquema` (`tests/db/test_concesiones_versionadas.py`,
    `@pytest.mark.db`) sigue siendo la comprobación fuerte contra el motor
    real; ésta es la que no necesita Postgres para fallar por el motivo
    correcto."""

    @pytest.mark.parametrize("fichero,constraint", _CONSTRAINTS_DE_MASCARA)
    def test_la_check_sigue_siendo_not_like_porcentaje_mascara_porcentaje(
        self, fichero, constraint
    ):
        # Se resuelve por el NOMBRE DE LA RESTRICCIÓN y no por el del
        # fichero (revisión de dientes, m-3). Aquí había un `pytest.skip`
        # cuando `ruta(fichero)` era `None`, así que superseder la
        # migración dejaba esta atadura sin vigilar y con código de salida
        # 0. `fichero` se conserva para el mensaje: dice dónde nació la
        # CHECK, mientras que lo que se compara es su definición vigente.
        camino = ultima_que_define(constraint)
        patron = _patron_not_like(camino.read_text(encoding="utf-8"), constraint)
        assert patron == f"%{MASCARA}%", (
            f"{constraint} ({fichero}) dice NOT LIKE '{patron}', pero MASCARA "
            f"en boe_agent.dominio.mascara es {MASCARA!r}: el patrón de la migración "
            f"y la constante del código ya no coinciden"
        )

    @pytest.mark.parametrize("fichero,vista", _VISTAS_DE_MASCARA)
    def test_la_vista_marca_con_el_mismo_patron_que_la_constante(self, fichero, vista):
        """El espejo con la polaridad contraria: una CHECK RECHAZA lo
        enmascarado, una vista lo MARCA. El operador cambia (`LIKE`, no
        `NOT LIKE`); el patrón no puede cambiar, porque es el mismo
        `MASCARA` el que decide qué es una persona física escondida por la
        fuente. Estrechar el patrón a `'*%'` -- el hueco exacto del
        Critical original -- pone esto rojo."""
        camino = ultima_que_define_vista(vista)
        cuerpo = cuerpo_de_vista(camino.read_text(encoding="utf-8"), vista)
        coincidencia = re.search(r"(?<!NOT )\bLIKE\s*'([^']*)'", cuerpo)
        assert coincidencia is not None, (
            f"la vista {vista!r} ({fichero}) no lleva ningún `LIKE`: el espejo "
            f"de la máscara no puede comprobarse contra ella"
        )
        patron = coincidencia.group(1)
        assert patron == f"%{MASCARA}%", (
            f"{vista} ({fichero}) dice LIKE '{patron}', pero MASCARA en "
            f"boe_agent.dominio.mascara es {MASCARA!r}: el patrón de la vista y "
            f"la constante del código ya no coinciden"
        )

    @pytest.mark.parametrize("fichero,funcion", _FUNCIONES_DE_MASCARA)
    def test_la_funcion_mira_con_el_mismo_patron_que_la_constante(self, fichero, funcion):
        """La tercera polaridad: una función no rechaza (CHECK) ni marca
        (vista) -- clasifica, para decidir qué forma de fila devolver. El
        patrón tampoco puede cambiar aquí: estrechar `'%*%'` a `'*%'` en
        `buscar_adjudicatarios` -- el hueco exacto del Critical original --
        volvería a dejar pasar como "NIF completo" un NIF con un `*` que no
        esté al principio."""
        camino = ultima_que_define_funcion(funcion)
        cuerpo = cuerpo_de_funcion(camino.read_text(encoding="utf-8"), funcion)
        coincidencia = re.search(r"(?:NOT\s+)?LIKE\s*'([^']*)'", cuerpo)
        assert coincidencia is not None, (
            f"la función {funcion!r} ({fichero}) no lleva ningún `LIKE`: el "
            f"espejo de la máscara no puede comprobarse contra ella"
        )
        patron = coincidencia.group(1)
        assert patron == f"%{MASCARA}%", (
            f"{funcion} ({fichero}) dice LIKE '{patron}', pero MASCARA en "
            f"boe_agent.dominio.mascara es {MASCARA!r}: el patrón de la función "
            f"y la constante del código ya no coinciden"
        )

    def test_ninguna_check_de_mascara_del_esquema_se_queda_fuera_de_la_lista(self):
        """La red que hace que la lista de arriba no envejezca sola: barre
        **todas** las migraciones buscando `NOT LIKE '%*%'` y comprueba que
        cada CHECK que lo usa está declarada en `_CONSTRAINTS_DE_MASCARA`.

        Sin esto, la lista es una segunda copia escrita a mano -- y una
        CHECK de máscara nueva, en `0009` o donde sea, nacería fuera de la
        red sin que nada se pusiera rojo. Es el defecto de completitud
        que `tests/db/test_concesiones_versionadas_esquema.py` tuvo que arreglar tres veces,
        aplicado al texto de las migraciones en vez de al catálogo."""
        declaradas = (
            {c for _, c in _CONSTRAINTS_DE_MASCARA}
            | {v for _, v in _VISTAS_DE_MASCARA}
            | {f for _, f in _FUNCIONES_DE_MASCARA}
        )
        encontradas = set()
        for sql in sorted((RAIZ / "migraciones").glob("*.sql")):
            encontradas |= constraints_que_mencionan(
                sql.read_text(encoding="utf-8"), MASCARA
            )
        assert encontradas == declaradas, (
            "las CHECK de máscara del esquema y _CONSTRAINTS_DE_MASCARA ya no "
            f"coinciden: sólo en el esquema {sorted(encontradas - declaradas)}, "
            f"sólo en la lista {sorted(declaradas - encontradas)}"
        )


class TestLasTresImportacionesComparten:
    """`fuentes/bdns.py`, `parseo/concesiones.py` y `db/concesiones_versionadas.py` tienen que
    importar estas funciones, no reescribirlas. Se compara identidad de
    objeto (`is`), a propósito y no equivalencia de comportamiento: una
    reimplementación local que hoy calcula exactamente lo mismo pasaría
    cualquier comparación de comportamiento y seguiría siendo la misma
    trampa que abrió el Critical -- dos copias que hoy coinciden y que
    nada ata a que sigan haciéndolo.

    Ver "romper la propiedad" en el report de esta tarea: quitar cualquiera
    de estas tres importaciones y sustituirla por
    `valor.strip().startswith("*")`/`"*" in valor` escrito a mano dentro
    del propio módulo hace que la prueba correspondiente aquí se ponga
    roja, mientras que cualquier test de comportamiento sobre ese mismo
    módulo -- que sólo comprueba entradas conocidas -- sigue en verde."""

    def test_bdns_importa_es_mascara_inicial(self):
        import boe_agent.fuentes.bdns as bdns

        assert bdns.es_mascara_inicial is mascara.es_mascara_inicial

    def test_concesiones_importa_las_dos_funciones(self):
        import boe_agent.parseo.concesiones as concesiones

        assert concesiones.es_mascara_inicial is mascara.es_mascara_inicial
        assert concesiones.contiene_mascara is mascara.contiene_mascara

    def test_l1_importa_las_dos_funciones_y_la_constante(self):
        from boe_agent.db import concesiones_versionadas

        assert concesiones_versionadas.es_mascara_inicial is mascara.es_mascara_inicial
        assert concesiones_versionadas.contiene_mascara is mascara.contiene_mascara
        assert concesiones_versionadas.MASCARA is mascara.MASCARA


class TestElBarridoNoTienePuntoCiego:
    """Menor 3 de la re-revisión, ronda 2: `constraints_que_mencionan`
    partía el SQL por las marcas `CONSTRAINT nombre` y recorría los trozos
    **entre** marcas, así que todo lo anterior a la primera quedaba fuera
    del barrido.

    Ahí es donde vive una guarda escrita **en línea sobre la columna**,
    que es una forma perfectamente idiomática y que PostgreSQL acepta sin
    nombre. Medido por la re-revisión: añadir
    `CHECK (nombre_preferido NOT LIKE '*%')` en línea -- la máscara
    ESTRECHADA, que es el hueco exacto del Critical original -- dejaba el
    barrido en 22 verdes.

    Para `entidad`/`entidad_nombre` la red de completitud lo taparía por
    el nombre automático que les pone PostgreSQL. Para una tabla futura sin
    esa red, no hay nada -- que es literalmente el argumento con el que
    este barrido existe.

    Estos tests no leen ninguna migración: le dan a la función un SQL
    construido aquí, para poder ejercitar la forma sin tocar el esquema
    real."""

    def test_ve_una_guarda_de_mascara_escrita_en_linea_sobre_la_columna(self):
        sql = (
            "CREATE TABLE t (\n"
            "  nombre text NOT NULL CHECK (nombre NOT LIKE '*%'),\n"
            "  CONSTRAINT t_otra_cosa CHECK (nombre <> '')\n"
            ");"
        )
        assert constraints_que_mencionan(sql, MASCARA) == {SIN_NOMBRE}

    def test_una_guarda_con_nombre_sigue_saliendo_con_su_nombre(self):
        sql = (
            "CREATE TABLE t (\n"
            "  nombre text NOT NULL,\n"
            "  CONSTRAINT t_no_enmascarado CHECK (nombre NOT LIKE '%*%')\n"
            ");"
        )
        assert constraints_que_mencionan(sql, MASCARA) == {"t_no_enmascarado"}

    def test_un_comentario_antes_del_primer_constraint_no_cuenta(self):
        """La cabecera de toda migración de este proyecto es un comentario
        larguísimo que cita patrones -- `0008` cita `'%*%'` varias veces
        antes de la primera `CONSTRAINT`. Mirar esa región sin quitar
        comentarios habría cambiado un punto ciego por un falso rojo
        permanente."""
        sql = (
            "-- Esta tabla lleva CHECK (nombre NOT LIKE '%*%') sobre el nombre.\n"
            "CREATE TABLE t (\n"
            "  nombre text NOT NULL,\n"
            "  CONSTRAINT t_no_vacio CHECK (nombre <> '')\n"
            ");"
        )
        assert constraints_que_mencionan(sql, MASCARA) == set()

    def test_el_cuerpo_de_una_vista_sale_con_el_nombre_de_la_vista(self):
        """Una vista puede llevar la regla de la máscara igual que una
        CHECK, y antes salía como `SIN_NOMBRE` -- un centinela que pide
        "nómbrala" por una guarda que ya tiene nombre. Ahora
        `CREATE VIEW <nombre>` es una marca más."""
        sql = (
            "CREATE VIEW v_algo AS\n"
            "SELECT nif, (nif LIKE '%*%') AS sin_clave FROM t;"
        )
        assert constraints_que_mencionan(sql, MASCARA) == {"v_algo"}

    def test_create_or_replace_view_tambien_es_una_marca(self):
        sql = (
            "CREATE OR REPLACE VIEW v_algo AS\n"
            "SELECT nif, (nif LIKE '%*%') AS sin_clave FROM t;"
        )
        assert constraints_que_mencionan(sql, MASCARA) == {"v_algo"}

    def test_el_cuerpo_de_una_funcion_sale_con_el_nombre_de_la_funcion(self):
        """Una función puede MIRAR la máscara para clasificar una fila,
        igual que una vista puede MARCARLA -- y antes de esta marca
        (P3b, 2026-09-24) ese `'%*%'` caía en la región anterior a la
        primera `CONSTRAINT`/`VIEW` y salía `SIN_NOMBRE` aunque la función
        tuviera nombre. Ahora `CREATE FUNCTION <nombre>` es una marca
        más."""
        sql = (
            "CREATE FUNCTION f(nif text) RETURNS boolean\n"
            "LANGUAGE sql STABLE\n"
            "AS $$\n"
            "  SELECT nif NOT LIKE '%*%'\n"
            "$$;"
        )
        assert constraints_que_mencionan(sql, MASCARA) == {"f"}

    def test_create_or_replace_function_tambien_es_una_marca(self):
        sql = (
            "CREATE OR REPLACE FUNCTION f(nif text) RETURNS boolean\n"
            "LANGUAGE sql STABLE\n"
            "AS $$\n"
            "  SELECT nif NOT LIKE '%*%'\n"
            "$$;"
        )
        assert constraints_que_mencionan(sql, MASCARA) == {"f"}

    def test_una_guarda_DETRAS_del_cierre_de_una_funcion_sigue_siendo_sin_nombre(self):
        """El mismo riesgo que con una vista, con su propia forma de
        cierre: el cuerpo de una función acaba en el `$$` que lo cierra
        SEGUIDO de `;`, no en el primer `;` a secas -- el cuerpo mismo
        puede llevar varios. Una guarda en línea escrita justo después de
        ese cierre no es de la función, y tiene que seguir saliendo con el
        centinela."""
        sql = (
            "CREATE FUNCTION f(nif text) RETURNS boolean\n"
            "LANGUAGE sql STABLE\n"
            "AS $$\n"
            "  SELECT nif NOT LIKE '%*%'\n"
            "$$;\n"
            "CREATE TABLE u (\n"
            "  nombre text NOT NULL CHECK (nombre NOT LIKE '*%')\n"
            ");"
        )
        assert constraints_que_mencionan(sql, MASCARA) == {"f", SIN_NOMBRE}

    def test_el_cierre_de_una_funcion_no_pegado_al_punto_y_coma_tiene_fin(self):
        """El barrido buscaba el literal `$$;` a secas para cerrar la
        región de una función. Una función escrita con la cláusula del
        lenguaje DESPUÉS del `$$` que cierra el cuerpo -- `$$ LANGUAGE sql
        STABLE;`, sintaxis válida y habitual -- no tiene ese literal en
        ningún sitio: el `;` que termina la sentencia va unas palabras
        después del `$$`, no pegado a él. Sin fin, la región de la función
        se comía todo lo que viniera detrás, incluida una guarda en línea
        que no es suya."""
        sql = (
            "CREATE FUNCTION f(nif text) RETURNS boolean\n"
            "AS $$\n"
            "  SELECT nif NOT LIKE '%*%'\n"
            "$$ LANGUAGE sql STABLE;\n"
            "CREATE TABLE u (\n"
            "  nombre text NOT NULL CHECK (nombre NOT LIKE '*%')\n"
            ");"
        )
        assert constraints_que_mencionan(sql, MASCARA) == {"f", SIN_NOMBRE}

    def test_una_check_en_linea_sigue_siendo_sin_nombre_habiendo_vistas(self):
        """La marca nueva no puede tapar la vieja: una guarda en línea
        DENTRO de un fichero que también crea vistas sigue saliendo con el
        centinela, no absorbida por la vista de al lado."""
        sql = (
            "CREATE TABLE t (\n"
            "  nombre text NOT NULL CHECK (nombre NOT LIKE '*%')\n"
            ");\n"
            "CREATE VIEW v_algo AS SELECT nombre FROM t;"
        )
        assert constraints_que_mencionan(sql, MASCARA) == {SIN_NOMBRE}

    def test_una_check_en_linea_DETRAS_de_una_vista_sigue_siendo_sin_nombre(self):
        """El riesgo que trae la marca nueva: una vista no tiene final si
        la región llega hasta la marca siguiente, así que una guarda en
        línea escrita detrás saldría bautizada con el nombre de la vista.
        Medido antes de cortar por el `;`: salía `v_algo`."""
        sql = (
            "CREATE VIEW v_algo AS SELECT nombre FROM t;\n"
            "CREATE TABLE u (\n"
            "  nombre text NOT NULL CHECK (nombre NOT LIKE '%*%')\n"
            ");"
        )
        assert constraints_que_mencionan(sql, MASCARA) == {SIN_NOMBRE}

    def test_una_mencion_antes_de_cualquier_marca_sigue_siendo_sin_nombre(self):
        """La región anterior a la PRIMERA marca se sigue mirando, sea esa
        marca una `CONSTRAINT` o un `CREATE VIEW`."""
        sql = (
            "UPDATE t SET marcado = true WHERE nombre LIKE '%*%';\n"
            "CREATE VIEW v_algo AS SELECT nombre FROM t;"
        )
        assert constraints_que_mencionan(sql, MASCARA) == {SIN_NOMBRE}

    def test_el_esquema_real_no_tiene_ninguna_guarda_sin_nombre(self):
        """Y la consecuencia sobre el esquema de verdad: si alguna
        migración llevara una guarda de máscara sin nombre,
        `_CONSTRAINTS_DE_MASCARA` no podría declararla (no hay nombre que
        declarar) y el barrido general se pondría rojo. Esto lo dice
        aparte y con un mensaje que explica qué hacer."""
        for sql in sorted((RAIZ / "migraciones").glob("*.sql")):
            encontradas = constraints_que_mencionan(
                sql.read_text(encoding="utf-8"), MASCARA
            )
            assert SIN_NOMBRE not in encontradas, (
                f"{sql.name} lleva una guarda de máscara SIN NOMBRE, escrita en "
                f"línea sobre la columna. Dale un `CONSTRAINT <nombre>` y "
                f"añádelo a _CONSTRAINTS_DE_MASCARA: una guarda sin nombre no "
                f"se puede declarar, y por tanto no se puede vigilar"
            )
