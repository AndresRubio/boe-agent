"""Cada CHECK de `0011` salta, y cada uno está clasificado.

Hermano de `tests/db/test_contratos_esquema.py`, y con el mismo cierre al
final: la lista de restricciones que el módulo clasifica se compara contra
`pg_constraint`, no contra sí misma, para que una CHECK añadida sin
clasificar no pase inadvertida.

Y con un control positivo delante, por la misma razón que allí: sin él toda
la clase de rechazos pasa porque no entra nada.
"""

from __future__ import annotations

import re

import psycopg
import pytest

from boe_agent.db import observaciones_boe as obs
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar

pytestmark = pytest.mark.db

TABLA = "observaciones_boe"


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _fila(conn, **cambios):
    """Un INSERT crudo, sin pasar por el módulo.

    Deliberadamente crudo: lo que se comprueba aquí es que la BASE rechaza,
    no que `registrar_observacion` se acuerde de comprobar. Un refactor que
    moviese la regla a un `if` de Python dejaría estos tests en rojo, que es
    justo lo que tienen que hacer.
    """
    fila = {
        "ventana": "2025-01-08",
        "desenlace": "completo",
        "sumario_id": "BOE-S-2025-7",
        "declarados": 42,
        "almacenados": 42,
        "error": None,
    }
    fila.update(cambios)
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO {TABLA}"
            " (ventana, desenlace, sumario_id, declarados, almacenados, error)"
            " VALUES (%(ventana)s, %(desenlace)s, %(sumario_id)s,"
            " %(declarados)s, %(almacenados)s, %(error)s)",
            fila,
        )


class TestLosCincoDesenlacesMedidosEntran:
    """Control positivo, y calibrado sobre enero de 2025 (31 días, medidos el
    2026-09-17 con 31 peticiones).

    Los tres primeros son los tres desenlaces que el mes REALMENTE produjo;
    los dos últimos no se observaron en enero y entran igual.
    """

    def test_un_dia_completo_entra(self, conn):
        # 24 de los 27 días de publicación llevaron sección 5A.
        _fila(conn)

    def test_un_dia_con_edicion_y_sin_5a_entra_con_declarados_cero(self, conn):
        """**La restricción que `0006` no pudo dar.**

        3 de los 27 días de publicación de enero de 2025 (11%) publicaron
        edición sin ninguna sección 5A: 2025-01-01, 2025-01-06 y
        2025-01-07 -- un martes corriente, no festivo. Son observaciones con
        ÉXITO cuyo conteo es cero, y `conteos_dia_total_elements_positivo`
        las declara inescribibles en el libro de BDNS.
        """
        _fila(
            conn, ventana="2025-01-07", desenlace="sin_5a",
            sumario_id="BOE-S-2025-6", declarados=0, almacenados=0,
        )

    def test_un_dia_sin_edicion_entra_sin_sumario_y_sin_cifras(self, conn):
        """Los 4 domingos de enero de 2025 (05, 12, 19 y 26) dieron 404.

        Es el motivo entero de esta tabla: en `l0_documentos` un domingo no
        deja nada, y `sin_edicion` y `nunca_intentado` son indistinguibles.
        """
        _fila(
            conn, ventana="2025-01-05", desenlace="sin_edicion",
            sumario_id=None, declarados=None, almacenados=None,
        )

    def test_un_dia_incompleto_entra(self, conn):
        # No observado en enero de 2025: ningún anuncio declarado dejó de
        # llegar. La rama existe por construcción del conjunto cerrado.
        _fila(conn, desenlace="incompleto", declarados=42, almacenados=41)

    def test_un_fallo_entra_con_su_diagnostico(self, conn):
        # Tampoco observado en enero: ni un `SumarioIlegible`, ni limitación
        # de ritmo a 1 petición/segundo.
        _fila(
            conn, desenlace="fallo", sumario_id=None,
            declarados=None, almacenados=None, error="SumarioIlegible",
        )

    def test_un_fallo_conserva_lo_que_llego_a_saber(self, conn):
        """El caso que `0006` tuvo que partir en dos columnas para no perder:
        el sumario llegó, el recorrido se cayó después. Aquí la rama `fallo`
        no exige nada de las cifras justamente para que ese día conserve las
        que alcanzó a averiguar."""
        _fila(
            conn, desenlace="fallo", sumario_id="BOE-S-2025-7",
            declarados=42, almacenados=17, error="TransportError",
        )


class TestCadaCheckSalta:
    @pytest.mark.parametrize(
        "cambios, restriccion",
        [
            # La etiqueta de ventana, igual que en `l0_documentos`: el barrido
            # fabrica fechas por aritmética y una etiqueta con otra forma no
            # empareja con ninguna fila de L0.
            #
            # Sobre un día `sin_edicion` a propósito: con un `sumario_id`
            # relleno, `..._sumario_anio_concuerda_con_ventana` también
            # saltaría (el año de la ventana ya no es el del identificador) y
            # sería la que se nombrase, porque Postgres evalúa las CHECK de
            # una tabla por orden alfabético de nombre. Una fila que sólo
            # puede violar una restricción es la única que prueba esa
            # restricción.
            ({"ventana": "08/01/2025", "desenlace": "sin_edicion",
              "sumario_id": None, "declarados": None, "almacenados": None},
             "observaciones_boe_ventana_es_fecha_iso"),
            ({"ventana": "2025-1-8", "desenlace": "sin_edicion",
              "sumario_id": None, "declarados": None, "almacenados": None},
             "observaciones_boe_ventana_es_fecha_iso"),
            # El identificador del sumario, tal y como lo declara la fuente.
            ({"sumario_id": "BOE-B-2025-7"},
             "observaciones_boe_sumario_id_bien_formado"),
            ({"sumario_id": "BOE-S-2025-"},
             "observaciones_boe_sumario_id_bien_formado"),
            ({"sumario_id": "BOE-S-2024-7"},
             "observaciones_boe_sumario_anio_concuerda_con_ventana"),
            # Las cifras. El cero es legítimo (`sin_5a`); el negativo no lo es
            # nunca, y sólo puede colarse por la rama `fallo`, que es la única
            # que la coherencia deja libre.
            ({"desenlace": "fallo", "declarados": -1, "error": "x"},
             "observaciones_boe_declarados_no_negativo"),
            ({"desenlace": "fallo", "almacenados": -1, "error": "x"},
             "observaciones_boe_almacenados_no_negativo"),
            # Un diagnóstico vacío no distingue nada.
            ({"desenlace": "fallo", "sumario_id": None, "declarados": None,
              "almacenados": None, "error": ""},
             "observaciones_boe_error_no_vacio"),
        ],
    )
    def test_la_restriccion_nombrada_es_la_que_salta(self, conn, cambios, restriccion):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, **cambios)
        assert exc.value.diag.constraint_name == restriccion


class TestLaCoherenciaEsTotalSobreLosCincoDesenlaces:
    """`observaciones_boe_desenlace_coherente`, rama a rama.

    Una restricción de coherencia que sólo cubriera un desenlace dejaría a
    los otros cuatro sin regla, que es el defecto que `0006` cerró con su
    `CASE` de cinco ramas. Aquí se comprueba rama a rama y **en las dos
    direcciones que importan**: la columna que falta y la columna que sobra.
    """

    @pytest.mark.parametrize(
        "cambios",
        [
            # `sin_edicion`: no hubo edición, así que no hubo sumario ni nadie
            # declaró nada. Un 0 aquí diría "declaró cero", que es `sin_5a`.
            pytest.param(
                {"desenlace": "sin_edicion", "sumario_id": "BOE-S-2025-7",
                 "declarados": None, "almacenados": None},
                id="sin_edicion_con_sumario",
            ),
            pytest.param(
                {"desenlace": "sin_edicion", "sumario_id": None,
                 "declarados": 0, "almacenados": 0},
                id="sin_edicion_declarando_cero",
            ),
            # `sin_5a`: hubo edición (luego hay identificador) y declaró cero.
            pytest.param(
                {"desenlace": "sin_5a", "sumario_id": None,
                 "declarados": 0, "almacenados": 0},
                id="sin_5a_sin_sumario",
            ),
            pytest.param(
                {"desenlace": "sin_5a", "declarados": None, "almacenados": None},
                id="sin_5a_sin_cifras",
            ),
            pytest.param(
                {"desenlace": "sin_5a", "declarados": 1, "almacenados": 1},
                id="sin_5a_declarando_algo",
            ),
            # `completo`: el conjunto almacenado ES el declarado, y el
            # declarado no es vacío -- un cero declarado es `sin_5a` y no
            # puede tener dos representaciones.
            pytest.param(
                {"desenlace": "completo", "almacenados": 41},
                id="completo_al_que_le_falta_uno",
            ),
            pytest.param(
                {"desenlace": "completo", "declarados": 0, "almacenados": 0},
                id="completo_con_cero_declarados",
            ),
            pytest.param(
                {"desenlace": "completo", "sumario_id": None},
                id="completo_sin_sumario",
            ),
            pytest.param(
                {"desenlace": "completo", "error": "algo"},
                id="completo_con_error",
            ),
            # `incompleto`: falta algo, de verdad.
            pytest.param(
                {"desenlace": "incompleto", "declarados": 42, "almacenados": 42},
                id="incompleto_que_esta_completo",
            ),
            pytest.param(
                {"desenlace": "incompleto", "declarados": 0, "almacenados": 0},
                id="incompleto_con_cero_declarados",
            ),
            # `fallo`: sin diagnóstico no es un fallo registrado, es un hueco.
            pytest.param(
                {"desenlace": "fallo", "error": None},
                id="fallo_sin_diagnostico",
            ),
            # Y el `ELSE false`: un desenlace desconocido no cae por el
            # hueco. Sin el `ELSE`, el `CASE` daría NULL y **un CHECK que
            # devuelve NULL pasa**; la fila entraría con cualquier
            # combinación de columnas apoyándose en que `..._desenlace_valido`
            # la cace. Con él, un desenlace nuevo tiene que venir a la
            # coherencia a declarar qué columnas le tocan.
            pytest.param({"desenlace": "vacia"}, id="desenlace_desconocido"),
        ],
    )
    def test_la_combinacion_incoherente_se_rechaza(self, conn, cambios):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, **cambios)
        assert exc.value.diag.constraint_name == "observaciones_boe_desenlace_coherente"

    @pytest.mark.parametrize("columna", ["declarados", "almacenados"])
    @pytest.mark.parametrize(
        "desenlace, declarados, almacenados",
        [("sin_5a", 0, 0), ("completo", 42, 42), ("incompleto", 42, 41)],
    )
    def test_una_cifra_a_NULL_no_se_cuela_por_el_NULL_del_CHECK(
        self, conn, desenlace, declarados, almacenados, columna
    ):
        """El agujero que tuvo la primera versión de la coherencia.

        `declarados = 0` con `declarados` a NULL devuelve NULL, y **un CHECK
        que devuelve NULL pasa**. Sin los `IS NOT NULL` explícitos de cada
        rama, un `sin_5a` sin ninguna cifra entraba -- y un día con edición y
        cero anuncios sin su cero es indistinguible de un día sin edición,
        que es el único hecho que esta tabla existe para separar.
        """
        cambios = {"desenlace": desenlace, "declarados": declarados,
                   "almacenados": almacenados, columna: None}
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, **cambios)
        assert exc.value.diag.constraint_name == "observaciones_boe_desenlace_coherente"


class TestNoHayTechoParaElConteoDeclarado:
    def test_un_dia_grande_entra(self, conn):
        """Enero de 2025: 905 anuncios declarados, mínimo 0, máximo 89, media
        33,5 -- sobre los 24 días con 5A, mínimo 6 y media 37,7. Un reparto de
        15x sobre un mes de evidencia no da base para ningún techo, y un techo
        congelado para siempre rechazaría un día real en cuanto el reparto se
        ensanche.
        """
        _fila(conn, declarados=89, almacenados=89)
        _fila(conn, ventana="2025-01-09", declarados=8900, almacenados=8900)

    def test_ninguna_restriccion_pone_un_limite_superior(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " JOIN pg_class t ON t.oid = c.conrelid"
                " WHERE t.relname = %s AND c.contype = 'c'",
                (TABLA,),
            )
            definiciones = [f[0] for f in cur.fetchall()]
        # `<` y `<=` sobre `declarados` sólo son legítimos comparando las dos
        # cifras entre sí (`almacenados < declarados`), nunca contra una
        # constante.
        con_techo = [
            d for d in definiciones
            if ("declarados <" in d or "declarados <=" in d)
            and "almacenados" not in d
        ]
        assert con_techo == [], con_techo


class TestNoSeRepiteElErrorDeCeroDeCeroSeisSeis:
    """`conteos_dia_total_elements_positivo` es exactamente por lo que este
    libro no puede ser aquél, y esta clase es el test que lo fija.

    Se comprueba por COMPORTAMIENTO y no por el texto de las definiciones:
    `observaciones_boe_desenlace_coherente` sí contiene un `declarados > 0`
    -- para `completo` e `incompleto`, donde un cero declarado sería el otro
    desenlace -- así que un test textual daría rojo sobre una tabla correcta.
    Lo que hay que demostrar es que el día real entra.
    """

    @pytest.mark.parametrize(
        "ventana, sumario_id",
        [("2025-01-01", "BOE-S-2025-1"),
         ("2025-01-06", "BOE-S-2025-5"),
         ("2025-01-07", "BOE-S-2025-6")],
    )
    def test_los_tres_dias_medidos_con_cero_anuncios_entran(
        self, conn, ventana, sumario_id
    ):
        """Los 3 días de enero de 2025 (11% de los 27 días de publicación)
        que publicaron edición sin ninguna sección 5A. El tercero es un
        martes corriente, no festivo: no es un caso de calendario."""
        _fila(conn, ventana=ventana, desenlace="sin_5a",
              sumario_id=sumario_id, declarados=0, almacenados=0)


class TestElGrano:
    def test_dos_observaciones_del_mismo_instante_son_la_misma_fila(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO {TABLA} (ventana, observado_en, desenlace,"
                " sumario_id, declarados, almacenados) VALUES"
                " ('2025-01-08', '2026-09-17 10:00+00', 'completo',"
                "  'BOE-S-2025-7', 42, 42)"
            )
            with pytest.raises(psycopg.errors.UniqueViolation):
                cur.execute(
                    f"INSERT INTO {TABLA} (ventana, observado_en, desenlace,"
                    " sumario_id, declarados, almacenados) VALUES"
                    " ('2025-01-08', '2026-09-17 10:00+00', 'incompleto',"
                    "  'BOE-S-2025-7', 42, 41)"
                )

    def test_dos_observaciones_del_mismo_dia_en_instantes_distintos_conviven(self, conn):
        """Append-only: el día que estuvo incompleto no se reescribe al
        completarlo.

        Los dos instantes van explícitos, y eso es una propiedad de la tabla
        y no un apaño del test: **`now()` es `transaction_timestamp()`**, así
        que dos filas escritas en la misma transacción comparten instante y
        chocan contra el grano. `registrar_observacion` confirma cada fila y
        no se lo encuentra; quien escriba a mano, sí.
        """
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO {TABLA} (ventana, observado_en, desenlace,"
                " sumario_id, declarados, almacenados) VALUES"
                " ('2025-01-08', '2026-09-17 10:00+00', 'incompleto',"
                "  'BOE-S-2025-7', 42, 41),"
                " ('2025-01-08', '2026-09-17 11:00+00', 'completo',"
                "  'BOE-S-2025-7', 42, 42)"
            )
            cur.execute(
                f"SELECT desenlace FROM {TABLA} ORDER BY observado_en"
            )
            assert [f[0] for f in cur.fetchall()] == ["incompleto", "completo"]


class TestLasRestriccionesEstanClasificadas:
    def test_ninguna_queda_sin_clasificar(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint c JOIN pg_class t"
                " ON t.oid = c.conrelid WHERE t.relname = %s"
                " AND c.contype = 'c'",
                (TABLA,),
            )
            en_la_base = {f[0] for f in cur.fetchall()}
        clasificadas = obs._CHECKS_DE_LA_FUENTE | obs._CHECKS_DE_ESTE_CODIGO
        assert en_la_base == clasificadas

    def test_las_dos_familias_son_disjuntas(self):
        assert not (obs._CHECKS_DE_LA_FUENTE & obs._CHECKS_DE_ESTE_CODIGO)


class TestElConjuntoCerradoDePythonEsElDeLaBase:
    def test_desenlace_valido_acepta_exactamente_DESENLACES(self, conn):
        """La promesa está pinchada, no sólo escrita: la constante del módulo
        se compara contra la definición que Postgres guarda, igual que
        `test_accion_valida_acepta_exactamente_ACCIONES` hace con `0006`."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c"
                " JOIN pg_class t ON t.oid = c.conrelid"
                " WHERE t.relname = %s AND c.conname ="
                " 'observaciones_boe_desenlace_valido'",
                (TABLA,),
            )
            definicion = cur.fetchone()[0]
        en_la_base = set(re.findall(r"'([a-z_0-9]+)'", definicion))
        assert en_la_base == set(obs.DESENLACES)
