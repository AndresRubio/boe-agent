"""El esquema de `cuarentena`: cada restricción rechaza lo suyo, nombrada. Los
INSERT son crudos: lo que se prueba es la columna, no el módulo."""

import re
from datetime import datetime, timezone

import psycopg
import pytest

from tests.apoyo.catalogo import columnas_not_null_de


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


# --- `l0_paginas` (para las filas de cuarentena que necesitan una página real
# --- a la que apuntar, tras la FK de la revisión C2) --------------------------

L0_VALIDA = {
    "fuente": "bdns",
    "endpoint": "concesiones/busqueda",
    "ventana": "2026-09-03",
    "pagina": 0,
    "fetched_at": datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc),
    "contenido": "[]",
    "content_hash": "c" * 64,
    "registros": 1,
    "registros_descartados": 0,
    "source_url": "https://www.infosubvenciones.es/bdnstrans/api/concesiones/busqueda",
    "parser_version": "l0-v1",
    "page_size": 200,
    "total_elements": 1,
}


def _insertar_l0_pagina(conn, **overrides) -> None:
    fila = {**L0_VALIDA, **overrides}
    columnas = list(fila.keys())
    placeholders = ", ".join(f"%({c})s" for c in columnas)
    conn.execute(
        f"INSERT INTO l0_paginas ({', '.join(columnas)}) VALUES ({placeholders})",
        fila,
    )


def _insertar_l0_pagina_si_falta(conn, **coordenadas) -> None:
    """Como `_insertar_l0_pagina`, pero idempotente sobre el grano: varios
    tests insertan más de una fila de cuarentena que comparte la misma
    página de L0 (p.ej. el mismo día reobservado con dos `parser_version`
    distintos), y la segunda provisión no debe chocar con la primera."""
    fila = {**L0_VALIDA, **coordenadas}
    columnas = list(fila.keys())
    placeholders = ", ".join(f"%({c})s" for c in columnas)
    conn.execute(
        f"INSERT INTO l0_paginas ({', '.join(columnas)}) VALUES ({placeholders}) "
        "ON CONFLICT ON CONSTRAINT l0_paginas_grano DO NOTHING",
        fila,
    )


# --- `cuarentena` ------------------------------------------------------------

#: Una fila válida completa. Como `CONCESION_VALIDA`, cada test parte de ella y
#: sólo cambia lo que quiere romper. Lleva ventana ISO, página y posición 0,
#: `invariante='instrumento_desconocido'`, un `detalle` sin asterisco y
#: `parcial`/`resuelta_en` a NULL: los acepta
#: `TestCuarentenaApuntaAUnaSolaPaginaDeL0::test_una_cuarentena_con_su_pagina_de_l0_se_acepta`,
#: que la inserta tal cual, y por eso no tienen test de aceptación propio
#: (comprobado mutando cada CHECK hasta rechazarlos, poda del 2026-10-13).
CUARENTENA_VALIDA = {
    "fuente": "bdns",
    "endpoint": "concesiones/busqueda",
    "ventana": "2026-09-03",
    "page_size": 200,
    "pagina": 0,
    "fetched_at": datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc),
    "posicion": 0,
    "id_origen": 7,
    "invariante": "instrumento_desconocido",
    "detalle": "el instrumento no empareja con ninguna fila de la taxonomía",
    "parcial": None,
    "parser_version": "l1-concesiones-v1",
    "resuelta_en": None,
}


def _insertar_cuarentena(conn, *, con_l0: bool = True, **overrides) -> None:
    """Inserta una fila de `cuarentena`.

    Desde la revisión (C2), `cuarentena` tiene una FK real contra
    `l0_paginas`: por defecto (`con_l0=True`) esta función provisiona antes,
    de forma idempotente, la página de L0 que le corresponde a las
    coordenadas de la fila -- así los tests que no están probando la FK en
    sí misma no tienen que preocuparse por ella. `con_l0=False` la salta,
    para los tests que sí quieren una fila sin página de L0 (comprobar que
    la FK rechaza) o cuyo valor a probar haría inválida la propia página de
    L0 de relleno (p.ej. `page_size=0`, que también rompería
    `l0_paginas_page_size_positivo`)."""
    fila = {**CUARENTENA_VALIDA, **overrides}
    if con_l0:
        _insertar_l0_pagina_si_falta(
            conn,
            fuente=fila["fuente"],
            endpoint=fila["endpoint"],
            ventana=fila["ventana"],
            page_size=fila["page_size"],
            pagina=fila["pagina"],
            fetched_at=fila["fetched_at"],
        )
    columnas = list(fila.keys())
    placeholders = ", ".join(f"%({c})s" for c in columnas)
    conn.execute(
        f"INSERT INTO cuarentena ({', '.join(columnas)}) VALUES ({placeholders})",
        fila,
    )


def _contar_cuarentena(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM cuarentena")
        (n,) = cur.fetchone()
    return n


@pytest.mark.db
class TestCuarentenaApuntaAUnaSolaPaginaDeL0:
    """Revisión, C2: las coordenadas de `cuarentena` tienen que resolver a
    UNA fila de L0, y antes de esta ronda no lo hacían -- faltaba
    `page_size`, que `0005` añadió al grano de `l0_paginas`. Ahora hay una
    FK real (`cuarentena_l0_paginas_fk`). Que rechaza una fila sin su página
    lo ata, por el camino de escritura y nombrándola,
    `test_cuarentena.py::TestCuarentena::test_sin_su_pagina_de_l0_es_una_fila_incoherente`.

    El test que queda es también la aceptación de `CUARENTENA_VALIDA` tal
    cual: ver el comentario de esa constante."""

    def test_una_cuarentena_con_su_pagina_de_l0_se_acepta(self, conn):
        _insertar_cuarentena(conn)
        conn.commit()
        assert _contar_cuarentena(conn) == 1


@pytest.mark.db
class TestCuarentenaVentanaEsIso:
    """`cuarentena_ventana_es_iso`, igual que `conteos_dia_ventana_es_iso`:
    confundir 'AAAA-MM-DD' con 'dd/mm/aaaa' escribiría una fila de
    cuarentena bajo una etiqueta que no empareja con ninguna página de L0."""

    @pytest.mark.parametrize("ventana", ["no soy una fecha", "03/09/2026", "", "2026-9-3"])
    def test_una_ventana_mal_formada_se_rechaza(self, conn, ventana):
        # con_l0=False: desde `0015` l0_paginas también exige una ventana
        # ISO (`l0_paginas_ventana_es_fecha_iso`), así que la página de
        # relleno fallaría antes del INSERT de cuarentena que se quiere aislar.
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, ventana=ventana, con_l0=False)
        assert excinfo.value.diag.constraint_name == "cuarentena_ventana_es_iso"
        conn.rollback()


@pytest.mark.db
class TestCuarentenaNoNegativos:
    @pytest.mark.parametrize(
        ("columna", "con_l0"),
        [
            # Sin página de relleno: `l0_paginas` también exige `pagina >= 0` y
            # fallaría antes de llegar al INSERT que se prueba.
            ("pagina", False),
            ("posicion", True),
        ],
    )
    def test_una_coordenada_negativa_se_rechaza(self, conn, columna, con_l0):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, **{columna: -1}, con_l0=con_l0)
        assert excinfo.value.diag.constraint_name == f"cuarentena_{columna}_no_negativa"
        conn.rollback()


@pytest.mark.db
class TestCuarentenaPageSizePositiva:
    """Revisión, C2: mismo umbral que `l0_paginas_page_size_positivo`."""

    @pytest.mark.parametrize("page_size", [0, -1])
    def test_page_size_no_positivo_se_rechaza(self, conn, page_size):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, page_size=page_size, con_l0=False)
        assert excinfo.value.diag.constraint_name == "cuarentena_page_size_positivo"
        conn.rollback()

    def test_page_size_positivo_se_acepta(self, conn):
        _insertar_cuarentena(conn, page_size=1)
        conn.commit()
        assert _contar_cuarentena(conn) == 1


@pytest.mark.db
class TestCuarentenaInvarianteValido:
    """`cuarentena_invariante_valido`: conjunto cerrado de CINCO valores tras
    la revisión (C3). Deliberadamente NO incluye `'persona_fisica'` --
    Global Constraint 1: una persona física no se pone en cuarentena, se
    lanza en crudo, porque una fila de cuarentena es persistencia y
    persistir a esa persona es exactamente lo que la restricción prohíbe.

    Que la CHECK rechaza `'persona_fisica'`, nombrándola, lo ata por el
    camino de escritura
    `test_cuarentena.py::TestCuarentena::test_un_invariante_fuera_del_conjunto_cerrado_es_una_fila_incoherente`;
    que el conjunto es exactamente éste, el test de `pg_get_constraintdef` de
    abajo. Poda del 2026-10-13."""

    @pytest.mark.parametrize("invariante", ["tipo_invalido", "fecha_invalida"])
    def test_un_invariante_que_ningun_camino_escribe_se_acepta(self, conn, invariante):
        """Sólo los dos que ningún otro test escribe en `cuarentena`. Una CHECK
        que los rechazara sin quitarlos de la lista
        (`AND invariante <> 'tipo_invalido'`) deja la lista de literales
        intacta, así que el test de `pg_get_constraintdef` no lo ve; sólo
        esto. `instrumento_desconocido` lo escribe `CUARENTENA_VALIDA`, y
        `campo_obligatorio_ausente` y `valor_fuera_de_rango` los escriben por
        el camino real `tests/comandos/test_proyeccion_cuarentena.py` y
        `tests/db/test_totales_anuales.py` (comprobado mutando la CHECK; el de
        `test_vistas.py` es un `INSERT` en crudo, no un camino real)."""
        _insertar_cuarentena(conn, invariante=invariante)
        conn.commit()
        assert _contar_cuarentena(conn) == 1

    def test_invariante_valido_acepta_exactamente_los_valores_del_conjunto_cerrado(
        self, conn
    ):
        """Revisión, m4: el nombre anterior de este test
        (`test_accion_valida_acepta_exactamente_los_cuatro_valores`) estaba
        copiado de `test_conteos.py` sin adaptarlo -- esta tabla no tiene
        ninguna columna `accion`, y el conjunto pasó de cuatro a cinco
        valores con C3. El recurso en sí (preguntarle a
        `pg_get_constraintdef` en vez de fiarse de que el comentario y el
        CHECK no diverjan) es el mismo que en `test_conteos.py`."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'cuarentena_invariante_valido'"
            )
            (definicion,) = cur.fetchone()
        assert set(re.findall(r"'([^']+)'", definicion)) == {
            "instrumento_desconocido",
            "campo_obligatorio_ausente",
            "tipo_invalido",
            "fecha_invalida",
            "valor_fuera_de_rango",
        }


@pytest.mark.db
class TestCuarentenaDetalleNoVacio:
    def test_detalle_vacio_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, detalle="")
        assert excinfo.value.diag.constraint_name == "cuarentena_detalle_no_vacio"
        conn.rollback()


@pytest.mark.db
class TestCuarentenaCamposDeTextoNoVacios:
    """Revisión, I1: `<> ''` en las columnas de texto NOT NULL de
    `cuarentena` que no tenían guarda (`ventana`, `invariante` y `detalle`
    ya quedan cubiertas por sus propios CHECK de forma/conjunto
    cerrado/vacío)."""

    @pytest.mark.parametrize(
        "columna,restriccion",
        [
            ("fuente", "cuarentena_fuente_no_vacio"),
            ("endpoint", "cuarentena_endpoint_no_vacio"),
            ("parser_version", "cuarentena_parser_version_no_vacio"),
        ],
    )
    def test_cadena_vacia_se_rechaza(self, conn, columna, restriccion):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, **{columna: ""})
        assert excinfo.value.diag.constraint_name == restriccion
        conn.rollback()


@pytest.mark.db
class TestCuarentenaResueltaDespues:
    def test_resuelta_en_anterior_a_detectada_en_se_rechaza(self, conn):
        detectada = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)
        resuelta = datetime(2026, 9, 3, 10, 0, tzinfo=timezone.utc)
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_cuarentena(conn, detectada_en=detectada, resuelta_en=resuelta)
        assert excinfo.value.diag.constraint_name == "cuarentena_resuelta_despues"
        conn.rollback()

    def test_resuelta_en_igual_o_posterior_a_detectada_en_se_acepta(self, conn):
        detectada = datetime(2026, 9, 3, 10, 0, tzinfo=timezone.utc)
        resuelta = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)
        _insertar_cuarentena(conn, detectada_en=detectada, resuelta_en=resuelta)
        conn.commit()
        assert _contar_cuarentena(conn) == 1


@pytest.mark.db
class TestCuarentenaGrano:
    """`cuarentena_grano`: reproyectar la misma observación con el mismo
    parser no puede duplicar la fila; con un parser distinto sí, porque es
    una observación nueva sobre el mismo registro. Revisión, C2: `page_size`
    se añadió al grano. La mitad "con otro parser sí" la ata, por el camino de
    escritura, `test_cuarentena.py::TestCuarentena::test_con_otro_parser_si_anade_una_fila`."""

    def test_la_misma_observacion_con_el_mismo_parser_viola_el_grano(self, conn):
        _insertar_cuarentena(conn)
        conn.commit()

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insertar_cuarentena(conn, detalle="otro detalle, misma observacion exacta")
        assert excinfo.value.diag.constraint_name == "cuarentena_grano"
        conn.rollback()
        assert _contar_cuarentena(conn) == 1

    def test_el_mismo_pagina_fetched_at_con_otro_page_size_no_viola_el_grano(self, conn):
        """`page_size` es parte del grano: dos páginas de L0 que sólo
        difieren en `page_size` son observaciones DISTINTAS, así que sus
        filas de cuarentena tampoco deben chocar."""
        _insertar_l0_pagina(conn, page_size=200)
        _insertar_l0_pagina(conn, page_size=10000, content_hash="d" * 64)
        conn.commit()

        _insertar_cuarentena(conn, page_size=200, con_l0=False)
        conn.commit()
        _insertar_cuarentena(conn, page_size=10000, con_l0=False)
        conn.commit()
        assert _contar_cuarentena(conn) == 2
        # Las 7 nullable a propósito, para que quede dicho aquí también:
        # nif_beneficiario, descripcion_cooficial, nivel2, nivel3,
        # codigo_invente, url_br, valid_to. 24 + 7 = las 31 columnas de la
        # tabla desde `0017`.


@pytest.mark.db
class TestColumnasNotNullDeLaCuarentena:
    def test_cuarentena_tiene_exactamente_las_columnas_not_null_esperadas(self, conn):
        assert columnas_not_null_de(conn, "cuarentena") == {
            "id",
            "fuente",
            "endpoint",
            "ventana",
            "page_size",
            "pagina",
            "fetched_at",
            "posicion",
            "invariante",
            "detalle",
            "parser_version",
            "detectada_en",
        }
