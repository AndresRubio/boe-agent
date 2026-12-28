"""La proyección de órganos: `contrato` vigente -> `organo` / `organo_grafia`.

## De dónde sale la población de cada test

La entrada de la proyección es `contrato` y nada más, así que cada test
siembra sus propias filas vigentes con un INSERT directo -- el mismo motivo
que `tests/db/test_convocantes.py` da para no pasar por el store: trocear en
documentos y lotes mediría la conducción de la unidad 16, no esta proyección.

Los compradores son los del corpus de `tests/fixtures/boe/anuncios/`, tal y
como `migraciones/0013_organos.sql` los transcribe: `Q2801660H` bajo dos
nombres (`ADIF - Presidencia` y `ADIF -Consejo de Administración`) y
`Q2826000H` bajo dos nombres y dos NUTS (`ES300` y `ES511`). Las dos formas
que esta unidad tiene que vigilar y que **no tienen instancia natural** son
sintéticas y se dice cuáles: dos `departamento_codigo` bajo un mismo NIF es
0 de 26 y 0 de 18, y un NIF de comprador que no cumpla `dominio.nif.CIF` es
0 de 26 y 0 de 18.

**Ningún test afirma 26 ni 18.** Esas cifras son de dos días de corpus y
viven en el diseño; aquí se afirman relaciones -- que la cobertura es total
sobre la población que el propio test sembró, que dos nombres bajo un NIF
son un órgano con dos grafías.
"""

import inspect
from decimal import Decimal
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

from boe_agent.db import organos
from boe_agent.db.organos import (
    CLAVE_DE_CANDADO,
    POBLACION_ORGANOS,
    UMBRAL_MERMA_ORGANOS,
    Cuota,
    DimensionMenguada,
    DimensionVacia,
    proyectar_organos,
)
from boe_agent.dominio.dominio_politica import DOMINIO_SIN_MAPEAR
from tests.db.test_vistas import _sembrar_contratos as _sembrar_contratos_a_medida

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/organos"
PARSER_VERSION = "test-organos"

#: El departamento que el CSV publicado sí mapea (`4335`, Sanidad -> 9). Se
#: nombra aquí una vez para que ningún test repita el número suelto.
DEPARTAMENTO_MAPEADO = "4335"
#: El departamento que el CSV publicado deja sin fila a propósito (`5140`,
#: Hacienda); `tests/dominio/test_dominio_politica.py` fija que siga fuera.
#: Fue `9586` mientras el CSV tenía una sola fila: desde que Transportes mapea
#: a 16, un código "sin mapear" elegido por no estar todavía rellenado deja de
#: serlo sin que ningún test de aquí lo note.
DEPARTAMENTO_SIN_MAPEAR = "5140"

#: Los compradores que se siembran por defecto: `(nif, nombre, nuts,
#: departamento_codigo, departamento_raw)`. Llevan las tres formas que el
#: corpus sí tiene -- dos nombres bajo un NIF, dos NUTS bajo otro, y una
#: fila SIN comprador -- porque son justo donde una clave equivocada o una
#: sola cuota de cobertura pasan en vacío.
COMPRADORES_MEDIDOS = [
    ("Q2801660H", "ADIF - Presidencia", "ES300", DEPARTAMENTO_SIN_MAPEAR, "Adif"),
    (
        "Q2801660H",
        "ADIF -Consejo de Administración",
        "ES300",
        DEPARTAMENTO_SIN_MAPEAR,
        "Adif",
    ),
    (
        "Q2826000H",
        "Dirección del Servicio de Gestión Económica de la AEAT",
        "ES300",
        DEPARTAMENTO_SIN_MAPEAR,
        "Hacienda",
    ),
    (
        "Q2826000H",
        "Delegación Especial de la AEAT en Cataluña",
        "ES511",
        DEPARTAMENTO_SIN_MAPEAR,
        "Hacienda",
    ),
    ("S2817015G", "Dirección General de Salud Pública", "ES300", DEPARTAMENTO_MAPEADO,
     "Ministerio de Sanidad"),
    (None, None, None, None, None),
]


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0013)."""
    return conexion_migrada


def _sembrar_contratos(
    conn, compradores, veces=1, importe="100.00", desplazamiento=0
) -> None:
    """Escribe `veces` filas vigentes de `contrato` por cada comprador.

    Cada comprador es `(nif, nombre, nuts, departamento_codigo,
    departamento_raw)`. Las columnas que esta proyección no mira se rellenan
    con lo mínimo que las CHECK de `0010` aceptan. `desplazamiento` mueve los
    `documento_id` para poder sembrar dos veces sobre la misma base sin
    chocar con `contrato_vigente_unico`."""
    filas = []
    for orden, comprador in enumerate(compradores):
        nif, nombre, nuts, dep_codigo, dep_raw = comprador
        for repeticion in range(veces):
            identificador = desplazamiento + orden * 1000 + repeticion + 1
            filas.append(
                {
                    "documento_id": f"BOE-B-2025-{identificador}",
                    "lote": None,
                    "adjudicatario_raw": "EMPRESA ADJUDICATARIA SL",
                    "nif_adjudicatario": "B12345678",
                    "importe_adjudicacion": Decimal(importe),
                    "nif_organo": nif,
                    "organo_raw": nombre,
                    "nuts_organo": nuts,
                    "departamento_codigo": dep_codigo,
                    "departamento_raw": dep_raw,
                    "fila_hash": f"{identificador:064x}",
                    "source_url": SOURCE_URL,
                    "parser_version": PARSER_VERSION,
                }
            )
    columnas = list(filas[0].keys())
    marcadores = ", ".join(f"%({c})s" for c in columnas)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO contrato ({', '.join(columnas)}) VALUES ({marcadores})",
            filas,
        )


def _documento(orden: int, repeticion: int) -> str:
    """El `documento_id` que `_sembrar_contratos` le da a la repetición
    `repeticion` del comprador `orden`, para poder enterrar exactamente las
    filas que un test quiere y no las que un patrón textual pille."""
    return f"BOE-B-2025-{orden * 1000 + repeticion + 1}"


def _enterrar(conn, condicion: str, parametros=()) -> int:
    """Pone lápida a las versiones vigentes que cumplan `condicion`: es lo
    que hace `db/contratos.py` cuando un anuncio cambia, y la única manera
    de que un órgano deje de aparecer."""
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE contrato SET valid_to = now() "
            f"WHERE valid_to IS NULL AND {condicion}",
            parametros,
        )
        return cur.rowcount


def _uno(conn, consulta: str, parametros=()):
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return cur.fetchone()[0]


def _todo(conn, consulta: str, parametros=()):
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return cur.fetchall()


def _otra_conexion(conn, dsn_contenedor):
    """Una segunda conexión a la MISMA base que `conn`, para reproducir las
    costuras de concurrencia del candado."""
    partes = urlsplit(dsn_contenedor)
    return psycopg.connect(urlunsplit(partes._replace(path=f"/{conn.info.dbname}")))


class TestTodoContratoConOrganoTieneFila:
    def test_cobertura_del_cien_por_cien_por_construccion(self, conn):
        # C1. El denominador sale de su propia consulta, nunca de la suma
        # del numerador: si comparten fuente, una fila que el agregado
        # pierda desaparece de las dos cifras a la vez.
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS)
        proyectar_organos(conn)
        huerfanas = _uno(
            conn,
            """
            SELECT count(*) FROM contrato c
            WHERE c.valid_to IS NULL AND c.nif_organo IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM organo o WHERE o.nif_organo = c.nif_organo)
            """,
        )
        assert huerfanas == 0

    def test_las_dos_cuotas_de_cobertura_son_dos(self, conn):
        # C2. La fixtura lleva una fila SIN `nif_organo` a propósito: sin
        # ella las dos cuotas coinciden y el test no distingue nada.
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS)
        resultado = proyectar_organos(conn)

        cobertura = resultado.cuota_cobertura
        assert (cobertura.numerador, cobertura.denominador) == (5, 5)
        assert "con órgano" in cobertura.poblacion

        con_organo = resultado.cuota_contratos_con_organo
        assert (con_organo.numerador, con_organo.denominador) == (5, 6)
        assert "con órgano" not in con_organo.poblacion

        # Lo que se afirma no es que las dos cifras existan, sino que no
        # son la misma: fundidas, la segunda publicaría 5/5.
        assert cobertura.denominador != con_organo.denominador
        assert cobertura.poblacion != con_organo.poblacion


class TestLaClaveEsElNifQuePublicaLaFuente:
    def test_dos_nombres_bajo_un_nif_son_un_organo_con_dos_grafias(self, conn):
        # Q2801660H: `ADIF - Presidencia` y `ADIF -Consejo de Administración`.
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS[:2])
        resultado = proyectar_organos(conn)
        assert _uno(conn, "SELECT count(*) FROM organo") == 1
        assert _uno(conn, "SELECT nif_organo FROM organo") == "Q2801660H"
        assert _uno(conn, "SELECT grafias FROM organo") == 2
        assert _uno(conn, "SELECT count(*) FROM organo_grafia") == 2
        # Cada nombre baja tal y como la fuente lo escribe: ni normalizado ni
        # arbitrado entre los dos.
        assert sorted(n for (n,) in _todo(conn, "SELECT organo_raw FROM organo_grafia")) == [
            "ADIF - Presidencia",
            "ADIF -Consejo de Administración",
        ]
        assert _uno(conn, "SELECT contratos_vigentes FROM organo") == 2
        assert resultado.organos_nuevos == 1

    def test_dos_nif_distintos_no_se_funden_por_parecerse_el_nombre(self, conn):
        _sembrar_contratos(
            conn,
            [
                ("Q2820002J", "Dirección General del CIEMAT", "ES300", "9586", "X"),
                ("Q2820002K", "Dirección General del CIEMAT", "ES300", "9586", "X"),
            ],
        )
        proyectar_organos(conn)
        assert _uno(conn, "SELECT count(*) FROM organo") == 2
        assert sorted(n for (n,) in _todo(conn, "SELECT nif_organo FROM organo")) == [
            "Q2820002J",
            "Q2820002K",
        ]

    def test_el_nombre_y_el_nuts_no_son_columnas_de_organo(self, conn):
        # C4. Q2826000H trae dos nombres Y dos NUTS (ES300, ES511).
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS[2:4])
        proyectar_organos(conn)
        columnas = {
            c for (c,) in _todo(
                conn,
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'organo'",
            )
        }
        # Ni con el nombre de `contrato` ni con el corto: una columna escalar
        # tendría que arbitrar entre dos valores igual de reales.
        assert {"organo_raw", "nombre", "nuts_organo", "nuts"}.isdisjoint(columnas), columnas
        assert sorted(n for (n,) in _todo(conn, "SELECT nuts_raw FROM organo_grafia")) \
            == ["ES300", "ES511"]
        assert _uno(conn, "SELECT grafias FROM organo") == 2


class TestElNifSinNombreSeProyecta:
    """`organo_raw` de `contrato` es nullable (`0013`): el parser publica
    `nif_organo` y `organo_raw` de forma independiente, y un comprador con
    NIF y sin nombre es publicable. La proyección no puede exigir lo que la
    fuente no promete."""

    def test_un_comprador_con_nif_y_sin_nombre_se_proyecta_con_grafia_raw_null(
        self, conn
    ):
        _sembrar_contratos(
            conn,
            [("S2817015G", None, None, None, None)],
        )
        proyectar_organos(conn)
        assert _uno(conn, "SELECT count(*) FROM organo") == 1
        assert _uno(conn, "SELECT nif_organo FROM organo") == "S2817015G"
        assert _uno(conn, "SELECT count(*) FROM organo_grafia") == 1
        assert _uno(conn, "SELECT organo_raw FROM organo_grafia") is None


class TestUnCaracterDeControlNoParaLaDimension:
    """El XML admite el tabulador y los dos saltos de línea dentro de un texto,
    y `contrato` guarda lo publicado. Ningún comprador los trae en la copia de
    la demo (`hechos-medidos.md`), así que estos son sintéticos."""

    @pytest.mark.parametrize("campo", range(5), ids=["nif", "nombre", "nuts", "codigo", "departamento"])
    @pytest.mark.parametrize("caracter", ["\t", "\n", "\r"], ids=["tab", "lf", "cr"])
    def test_se_escribe_tal_cual_y_su_contrato_encuentra_su_organo(
        self, conn, campo, caracter
    ):
        comprador = ["Q2801660H", "ADIF", "ES300", DEPARTAMENTO_SIN_MAPEAR, "Adif"]
        comprador[campo] = f"{comprador[campo][:2]}{caracter}{comprador[campo][2:]}"
        _sembrar_contratos(conn, [tuple(comprador)])

        resultado = proyectar_organos(conn)

        assert _todo(
            conn,
            "SELECT nif_organo, organo_raw, nuts_raw, departamento_codigo_raw, "
            "departamento_raw FROM organo_grafia",
        ) == [tuple(comprador)]
        assert resultado.cuota_cobertura.porcentaje == 100
        assert _uno(
            conn,
            "SELECT count(*) FROM v_adjudicacion WHERE dominio_politica IS NULL",
        ) == 0

    def test_dos_nombres_que_solo_difieren_en_el_blanco_son_dos_grafias(self, conn):
        _sembrar_contratos(
            conn,
            [
                ("Q2801660H", "ADIF\tPresidencia", "ES300", None, None),
                ("Q2801660H", "ADIF Presidencia", "ES300", None, None),
            ],
        )
        proyectar_organos(conn)
        assert _uno(conn, "SELECT grafias FROM organo") == 2
        assert _uno(conn, "SELECT count(*) FROM organo_grafia") == 2


class TestElDepartamentoNoSeArbitra:
    def test_un_comprador_de_dos_dominios_se_escribe_sin_mapear_y_los_demas_con_el_suyo(
        self, conn
    ):
        # C5. Medido 0 de 26 y 0 de 18: sintético a propósito. `9586` es
        # Transportes (16) y `4335` Sanidad (9): el dinero tendría dos áreas
        # posibles, así que el órgano se escribe sin mapear (T1 §2.11) y no
        # arrastra al resto de la dimensión.
        _sembrar_contratos(
            conn,
            [
                ("Q2801660H", "ADIF - Presidencia", "ES300", "9586", "Adif"),
                ("Q2801660H", "ADIF - Presidencia", "ES300", "4335", "Adif"),
                ("S2817015G", "Salud Pública", "ES300", "4335", "Sanidad"),
            ],
        )
        resultado = proyectar_organos(conn)
        conn.commit()
        assert _todo(
            conn,
            "SELECT nif_organo, dominio_politica, departamento_codigo "
            "FROM organo ORDER BY nif_organo",
        ) == [
            ("Q2801660H", DOMINIO_SIN_MAPEAR, None),
            ("S2817015G", 9, "4335"),
        ]
        # Los dos códigos siguen a la vista en `organo_grafia`.
        assert _uno(
            conn,
            "SELECT array_agg(departamento_codigo_raw ORDER BY departamento_codigo_raw) "
            "FROM organo_grafia WHERE nif_organo = 'Q2801660H'",
        ) == ["4335", "9586"]
        assert resultado.incoherentes == (("Q2801660H", ("4335", "9586")),)
        assert resultado.cuota_incoherentes == Cuota(1, 2, POBLACION_ORGANOS)
        # Esa lista sigue significando "varios códigos de un mismo dominio".
        assert resultado.organos_con_varios_departamentos == ()
        assert resultado.cuota_varios_departamentos.numerador == 0
        # Las cuotas cuentan lo escrito: el incoherente no tiene dominio, y su
        # 0 es un valor más de los escritos, junto al 9 del otro.
        assert resultado.cuota_con_dominio.numerador == 1
        assert resultado.cuota_dominios_distintos.numerador == 2

    def test_un_comprador_de_un_solo_dominio_no_es_incoherente(self, conn):
        _sembrar_contratos(
            conn,
            [
                ("Q2801660H", "ADIF - Presidencia", "ES300", "9575", "Uno"),
                ("Q2801660H", "ADIF - Presidencia", "ES300", "9586", "Otro"),
            ],
        )
        resultado = proyectar_organos(conn)
        assert _uno(conn, "SELECT dominio_politica FROM organo") == 16
        assert _uno(conn, "SELECT departamento_codigo FROM organo") is None
        assert resultado.incoherentes == ()
        assert resultado.cuota_incoherentes == Cuota(0, 1, POBLACION_ORGANOS)
        assert len(resultado.organos_con_varios_departamentos) == 1

    def test_un_departamento_ausente_no_contradice_al_publicado(self, conn):
        _sembrar_contratos(
            conn,
            [
                ("Q2801660H", "ADIF - Presidencia", "ES300", "9586", "Adif"),
                ("Q2801660H", "ADIF - Presidencia", "ES300", None, None),
            ],
        )
        proyectar_organos(conn)
        assert _uno(conn, "SELECT departamento_codigo FROM organo") == "9586"


#: Un código que ningún ministerio lleva, sintético a propósito: hace falta un
#: segundo código sin fila en el CSV junto a `DEPARTAMENTO_SIN_MAPEAR`, y uno
#: real podría ganar fila el día que alguien la rellene.
DEPARTAMENTO_SIN_MAPEAR_SINTETICO = "0000"


class TestVariosDepartamentosDelMismoDominio:
    """Medido el 2026-10-25 sobre enero-junio de 2025 en 5433: `S2800568D`
    publica `9589` (Economía) en dos contratos y `9595` (Transformación
    Digital) en uno. Ninguno de los dos tiene fila en el CSV, así que el
    dominio es 0 con cualquiera de ellos y no hay dinero que atribuir mal."""

    def test_dos_codigos_sin_mapear_dejan_el_departamento_vacio(self, conn):
        _sembrar_contratos(
            conn,
            [
                ("S2800568D", "Junta de Contratación", "ES300",
                 DEPARTAMENTO_SIN_MAPEAR, "Uno"),
                ("S2800568D", "Secretaría General", "ES300",
                 DEPARTAMENTO_SIN_MAPEAR_SINTETICO, "Otro"),
            ],
        )
        resultado = proyectar_organos(conn)
        assert _uno(conn, "SELECT departamento_codigo FROM organo") is None
        assert _uno(conn, "SELECT dominio_politica FROM organo") == 0
        # Los dos códigos siguen a la vista, cada uno en su grafía.
        assert _uno(
            conn,
            "SELECT array_agg(departamento_codigo_raw ORDER BY departamento_codigo_raw) "
            "FROM organo_grafia",
        ) == sorted([DEPARTAMENTO_SIN_MAPEAR, DEPARTAMENTO_SIN_MAPEAR_SINTETICO])
        assert resultado.organos_con_varios_departamentos == (
            ("S2800568D",
             tuple(sorted([DEPARTAMENTO_SIN_MAPEAR, DEPARTAMENTO_SIN_MAPEAR_SINTETICO])),
             0),
        )
        cuota = resultado.cuota_varios_departamentos
        assert (cuota.numerador, cuota.denominador) == (1, 1)
        assert "órganos vigentes" in cuota.poblacion

    def test_dos_codigos_del_mismo_dominio_mapeado_conservan_el_dominio(self, conn):
        # `9575` y `9586` mapean los dos a 16 en el CSV publicado. El
        # dominio sale del conjunto de códigos, no de un departamento vacío:
        # `dominio_de(None)` daría 0 y borraría un área que sí se conoce.
        _sembrar_contratos(
            conn,
            [
                ("Q2801660H", "ADIF - Presidencia", "ES300", "9575", "Uno"),
                ("Q2801660H", "ADIF - Presidencia", "ES300", "9586", "Otro"),
            ],
        )
        resultado = proyectar_organos(conn)
        assert _uno(conn, "SELECT departamento_codigo FROM organo") is None
        assert _uno(conn, "SELECT dominio_politica FROM organo") == 16
        assert resultado.cuota_con_dominio.numerador == 1

    def test_un_solo_departamento_no_entra_en_la_lista(self, conn):
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS)
        resultado = proyectar_organos(conn)
        assert resultado.organos_con_varios_departamentos == ()
        assert resultado.cuota_varios_departamentos.numerador == 0


class TestElDominioDesconocidoSeCuenta:
    def test_un_departamento_sin_fila_en_el_csv_da_el_centinela(self, conn):
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS)
        proyectar_organos(conn)
        assert _uno(
            conn,
            "SELECT dominio_politica FROM organo WHERE nif_organo = 'Q2801660H'",
        ) == 0
        assert _uno(
            conn,
            "SELECT dominio_politica FROM organo WHERE nif_organo = 'S2817015G'",
        ) == 9
        # Ninguna fila se queda fuera por no estar mapeada.
        assert _uno(conn, "SELECT count(*) FROM organo") == 3

    def test_la_cuota_de_mapeados_sale_sobre_organos_y_no_sobre_contratos(self, conn):
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS, veces=2)
        resultado = proyectar_organos(conn)
        cuota = resultado.cuota_con_dominio
        # 1 de los 3 órganos está mapeado; sobre contratos sería 2 de 10.
        assert (cuota.numerador, cuota.denominador) == (1, 3)
        assert "órganos vigentes" in cuota.poblacion
        assert "contratos vigentes" not in cuota.poblacion
        assert cuota.denominador != resultado.contratos_vigentes

    def test_los_valores_distintos_de_dominio_se_publican(self, conn):
        # Lo que sustituye a una cota superior en una CHECK congelada: un
        # área 22 se ve en la salida en vez de abortar la pasada.
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS)
        resultado = proyectar_organos(conn)
        cuota = resultado.cuota_dominios_distintos
        assert (cuota.numerador, cuota.denominador) == (2, 3)
        assert "órganos vigentes" in cuota.poblacion


class TestElNifDelCompradorSeMideNoSeExige:
    def test_un_nif_que_no_cumple_cif_se_guarda_y_se_cuenta(self, conn):
        # Sintético: 0 de 26 y 0 de 18 incumplen. La columna no lleva CHECK
        # de formato a propósito, así que lo que hay es un recuento.
        _sembrar_contratos(
            conn,
            [
                ("Q2801660H", "ADIF - Presidencia", "ES300", "9586", "Adif"),
                ("12345678Z", "Un comprador con forma de DNI", None, "9586", "X"),
            ],
        )
        resultado = proyectar_organos(conn)
        assert _uno(conn, "SELECT count(*) FROM organo") == 2
        cuota = resultado.cuota_nif_valido
        assert (cuota.numerador, cuota.denominador) == (1, 2)
        assert "órganos vigentes" in cuota.poblacion


class TestNuncaBorra:
    def test_un_organo_que_deja_de_aparecer_conserva_fila_y_grafias(self, conn):
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS, veces=10)
        proyectar_organos(conn)
        conn.commit()
        grafias_antes = _uno(conn, "SELECT count(*) FROM organo_grafia")

        # 10 de 50 filas con comprador: el 80 % sobrevive, justo en el
        # umbral, así que lo que se mide aquí es la retención y no la guarda.
        assert _enterrar(conn, "nif_organo = %s", ("S2817015G",)) == 10
        proyectar_organos(conn)

        assert _uno(conn, "SELECT count(*) FROM organo") == 3
        assert _uno(
            conn,
            "SELECT contratos_vigentes FROM organo WHERE nif_organo = 'S2817015G'",
        ) == 0
        assert _uno(
            conn,
            "SELECT importe_adjudicacion_vigente FROM organo "
            "WHERE nif_organo = 'S2817015G'",
        ) == Decimal("0")
        assert _uno(conn, "SELECT count(*) FROM organo_grafia") == grafias_antes
        assert _uno(
            conn,
            "SELECT veces FROM organo_grafia WHERE nif_organo = 'S2817015G'",
        ) == 0

    def test_las_grafias_de_un_organo_vivo_tambien_se_retienen(self, conn):
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS, veces=10)
        proyectar_organos(conn)
        conn.commit()

        # Sólo una de las dos grafías de Q2801660H deja de aparecer.
        assert _enterrar(
            conn, "organo_raw = %s", ("ADIF -Consejo de Administración",)
        ) == 10
        proyectar_organos(conn)

        assert _uno(
            conn,
            "SELECT veces FROM organo_grafia "
            "WHERE organo_raw = 'ADIF -Consejo de Administración'",
        ) == 0
        assert _uno(
            conn, "SELECT grafias FROM organo WHERE nif_organo = 'Q2801660H'"
        ) == 1
        assert _uno(
            conn,
            "SELECT contratos_vigentes FROM organo WHERE nif_organo = 'Q2801660H'",
        ) == 10


class TestLasGuardas:
    def test_una_dimension_menguada_no_se_escribe(self, conn):
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS, veces=10)
        proyectar_organos(conn)
        conn.commit()

        # 40 de 50 enterradas: quedan 10, el 20 % -- por debajo del 80 %.
        supervivientes = 50 - _enterrar(conn, "nif_organo <> %s", ("S2817015G",))
        assert supervivientes == 10

        with pytest.raises(DimensionMenguada) as excinfo:
            proyectar_organos(conn)
        mensaje = str(excinfo.value)
        assert "10" in mensaje and "50" in mensaje
        assert "órganos vigentes" in mensaje
        assert f"{UMBRAL_MERMA_ORGANOS:.0%}" in mensaje
        assert _uno(conn, "SELECT sum(contratos_vigentes) FROM organo") == 50

    def test_una_merma_por_encima_del_umbral_se_aplica(self, conn):
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS, veces=10)
        proyectar_organos(conn)
        conn.commit()

        assert _enterrar(
            conn,
            "documento_id = ANY(%s)",
            ([_documento(4, r) for r in range(5)],),
        ) == 5
        proyectar_organos(conn)
        assert _uno(conn, "SELECT sum(contratos_vigentes) FROM organo") == 45

    def test_una_dimension_vacia_sobre_contratos_vigentes_levanta(self, conn):
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS, veces=10)
        proyectar_organos(conn)
        conn.commit()

        assert _enterrar(conn, "nif_organo IS NOT NULL") == 50
        with pytest.raises(DimensionVacia) as excinfo:
            proyectar_organos(conn)
        mensaje = str(excinfo.value)
        assert "50" in mensaje
        assert "órganos" in mensaje
        assert _uno(conn, "SELECT sum(contratos_vigentes) FROM organo") == 50

    def test_no_hay_bandera_para_saltarse_la_guarda(self):
        # La lista entera de parámetros, no la ausencia de un nombre: una
        # bandera puede llamarse `forzar`, `saltar_guarda` o `**opciones`.
        # El precio es que un parámetro inocuo también pone esto en rojo, y
        # quien lo añada tiene que venir aquí a decir que no salta ninguna
        # guarda.
        assert list(inspect.signature(proyectar_organos).parameters) == ["conn"]

    def test_dos_pasadas_seguidas_no_mueven_ninguna_fila(self, conn):
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS, veces=3)
        proyectar_organos(conn)
        conn.commit()
        consulta = (
            "SELECT nif_organo, departamento_codigo, dominio_politica, "
            "contratos_vigentes, importe_adjudicacion_vigente, grafias "
            "FROM organo ORDER BY nif_organo"
        )
        antes = _todo(conn, consulta)
        grafias_antes = _todo(
            conn,
            "SELECT nif_organo, clave_grafia, veces FROM organo_grafia "
            "ORDER BY nif_organo, clave_grafia",
        )

        segundo = proyectar_organos(conn)

        assert _todo(conn, consulta) == antes
        assert _todo(
            conn,
            "SELECT nif_organo, clave_grafia, veces FROM organo_grafia "
            "ORDER BY nif_organo, clave_grafia",
        ) == grafias_antes
        assert segundo.organos_nuevos == 0
        assert segundo.grafias_nuevas == 0


class TestElUpsertActualizaLoQueCambio:
    def test_la_segunda_pasada_mueve_grafias_contratos_importe_y_dominio(self, conn):
        _sembrar_contratos(
            conn,
            [("Q2801660H", "ADIF - Presidencia", "ES300", DEPARTAMENTO_SIN_MAPEAR,
              "Adif")],
            veces=20,
        )
        proyectar_organos(conn)
        conn.commit()
        assert _uno(conn, "SELECT dominio_politica FROM organo") == 0

        # El departamento pasa a uno mapeado y aparece una segunda grafía.
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE contrato SET departamento_codigo = %s WHERE valid_to IS NULL",
                (DEPARTAMENTO_MAPEADO,),
            )
        _sembrar_contratos(
            conn,
            [(
                "Q2801660H",
                "ADIF -Consejo de Administración",
                "ES300",
                DEPARTAMENTO_MAPEADO,
                "Adif",
            )],
            veces=5,
            desplazamiento=100_000,
        )

        proyectar_organos(conn)

        assert _uno(conn, "SELECT dominio_politica FROM organo") == 9
        assert _uno(conn, "SELECT grafias FROM organo") == 2
        assert _uno(conn, "SELECT contratos_vigentes FROM organo") == 25
        assert _uno(conn, "SELECT importe_adjudicacion_vigente FROM organo") == Decimal(
            "2500.00"
        )
        assert _uno(conn, "SELECT departamento_codigo FROM organo") == \
            DEPARTAMENTO_MAPEADO
        # `organo_grafia.veces` es el recuento real de esta pasada, no un
        # marcador de presencia: 20, no 1.
        assert _uno(
            conn,
            "SELECT veces FROM organo_grafia WHERE organo_raw = 'ADIF - Presidencia'",
        ) == 20


class TestElCandadoYLaTransaccion:
    def test_la_proyeccion_toma_un_candado_de_transaccion(self, conn, dsn_contenedor):
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS)
        proyectar_organos(conn)
        otra = _otra_conexion(conn, dsn_contenedor)
        try:
            with otra.cursor() as cur:
                cur.execute(
                    "SELECT pg_try_advisory_xact_lock(%s)", (CLAVE_DE_CANDADO,)
                )
                (libre,) = cur.fetchone()
            assert libre is False, "otra proyección podría entrar a la vez"
        finally:
            otra.rollback()
            otra.close()

    def test_el_candado_se_suelta_al_deshacer(self, conn, dsn_contenedor):
        """Control positivo: un candado que no se soltara sería peor que no
        tenerlo. Es de transacción, así que el `rollback` del llamante lo
        libera -- incluido el camino en el que la proyección lanza."""
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS)
        proyectar_organos(conn)
        conn.rollback()
        otra = _otra_conexion(conn, dsn_contenedor)
        try:
            with otra.cursor() as cur:
                cur.execute(
                    "SELECT pg_try_advisory_xact_lock(%s)", (CLAVE_DE_CANDADO,)
                )
                (libre,) = cur.fetchone()
            assert libre is True
        finally:
            otra.rollback()
            otra.close()

    def test_la_clave_del_candado_es_un_literal_y_no_depende_del_proceso(self, conn):
        # `hash()` del nombre del módulo depende de `PYTHONHASHSEED`: dos
        # procesos tomarían candados distintos y se creerían a salvo.
        assert isinstance(CLAVE_DE_CANDADO, int)
        assert CLAVE_DE_CANDADO != hash(organos.__name__)

    def test_sin_transaccion_del_llamante_no_proyecta(self, conn):
        conn.autocommit = True
        with pytest.raises(ValueError) as excinfo:
            proyectar_organos(conn)
        assert "autocommit" in str(excinfo.value)


class TestElSuperviviente:
    def test_todos_los_organos_presentes_pero_hundidos_es_una_merma(self, conn):
        # Los 3 órganos siguen apareciendo -- cada uno conserva una fila
        # viva --, pero pierden 9 de cada 10: la dimensión sigue "completa"
        # en claves y hundida en recuentos.
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS, veces=10)
        proyectar_organos(conn)
        conn.commit()

        vivos = [_documento(orden, 0) for orden in range(5)]
        enterradas = _enterrar(
            conn,
            "nif_organo IS NOT NULL AND NOT (documento_id = ANY(%s))",
            (vivos,),
        )
        assert enterradas == 45

        with pytest.raises(DimensionMenguada) as excinfo:
            proyectar_organos(conn)
        assert "5" in str(excinfo.value) and "50" in str(excinfo.value)
        assert _uno(conn, "SELECT sum(contratos_vigentes) FROM organo") == 50


class TestElDineroEsDecimal:
    def test_mil_centimos_no_arrastran_error_de_coma_flotante(self, conn):
        # 1.000 filas de 0,01 del MISMO NIF pero con nombres DISTINTOS --
        # así el `GROUP BY` de SQL no las junta antes de que el pliegue de
        # Python las sume, que es donde vive la acumulación en coma
        # flotante. `sum(0.01 * 1000)` en `float` se queda en
        # 9,999999999999831, no en 10,00.
        _sembrar_contratos(
            conn,
            [
                ("Q2801660H", f"ADIF{' ' * (k + 1)}Presidencia", "ES300", "9586", "X")
                for k in range(1000)
            ],
            importe="0.01",
        )
        proyectar_organos(conn)
        assert _uno(conn, "SELECT count(*) FROM organo") == 1
        assert _uno(
            conn, "SELECT importe_adjudicacion_vigente FROM organo"
        ) == Decimal("10.00")


class TestElDenominadorDeCoberturaEsIndependiente:
    def test_filas_huerfanas_del_agregado_bajan_la_cuota_por_debajo_del_cien(
        self, conn, monkeypatch
    ):
        # Si el denominador fuese la suma de `veces` del agregado, esta
        # mutación publicaría el 100 % igualmente: las dos cifras bajarían
        # juntas. Por eso lo que se afirma es la desigualdad.
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS, veces=2)
        original = organos._agregado_de_l1

        def agregado_sin_un_nif(conn):
            return [fila for fila in original(conn) if fila[0] != "S2817015G"]

        monkeypatch.setattr(organos, "_agregado_de_l1", agregado_sin_un_nif)

        resultado = proyectar_organos(conn)
        cuota = resultado.cuota_cobertura
        assert cuota.numerador < cuota.denominador
        assert cuota.denominador == 10


class TestLasCuotasLlevanDenominador:
    def test_cada_cuota_nombra_su_poblacion(self, conn):
        _sembrar_contratos(conn, COMPRADORES_MEDIDOS, veces=2)
        resultado = proyectar_organos(conn)

        varias = resultado.cuota_con_varias_grafias
        assert (varias.numerador, varias.denominador) == (2, 3)
        assert "órganos vigentes" in varias.poblacion

        retenidos = resultado.cuota_retenidos_a_cero
        assert (retenidos.numerador, retenidos.denominador) == (0, 3)
        assert "conocidos" in retenidos.poblacion

        contratos = resultado.cuota_contratos_con_organo
        assert (contratos.numerador, contratos.denominador) == (10, 12)
        assert "contratos vigentes" in contratos.poblacion


class TestElRetenidoSeMideSobreOrganosConocidos:
    """C1 §21: numerador y denominador de `cuota_retenidos_a_cero` eran
    conjuntos disjuntos -- un retenido nunca está en `len(organos)`, así
    que la cuota no medía una parte de nada y podía superar el 100 %."""

    def test_un_retenido_entre_cuatro_conocidos_da_uno_de_cuatro(self, conn):
        # Tres compradores grandes (27 contratos cada uno) y uno pequeño
        # (9): enterrar el pequeño entero pierde 9 de 90 -- 90% sobrevive,
        # por encima de UMBRAL_MERMA_ORGANOS, así que la guarda no salta.
        grandes = [
            ("Q2801660H", "ADIF - Presidencia", "ES300", DEPARTAMENTO_SIN_MAPEAR, "Adif"),
            ("Q2826000H", "AEAT", "ES300", DEPARTAMENTO_SIN_MAPEAR, "Hacienda"),
            ("S2817015G", "Salud Pública", "ES300", DEPARTAMENTO_MAPEADO, "Sanidad"),
        ]
        pequeno = [("Q2820002J", "CIEMAT", "ES300", DEPARTAMENTO_SIN_MAPEAR, "X")]
        _sembrar_contratos(conn, grandes, veces=27)
        _sembrar_contratos(conn, pequeno, veces=9, desplazamiento=100_000)
        proyectar_organos(conn)
        conn.commit()

        _enterrar(conn, "nif_organo = %s", ("Q2820002J",))
        resultado = proyectar_organos(conn)

        retenidos = resultado.cuota_retenidos_a_cero
        # La lectura honesta es 1 de 4 -- vigentes (3) + retenidos (1) --
        # no 1 de 3, que es lo que `len(organos)` solo publicaba.
        assert (retenidos.numerador, retenidos.denominador) == (1, 4)
        assert "conocidos" in retenidos.poblacion
        assert retenidos.porcentaje == 25.0


class TestUnLoteCompartidoCuentaSuDineroUnaVez:
    """S9c (DS9c-2, diseño §2.2). `organo.importe_adjudicacion_vigente` es
    el dinero del órgano **una vez por lote**: un lote con tres
    adjudicatarios publica un solo importe, repetido en las tres filas, y
    sumar las filas lo contaría tres veces. `contratos_vigentes` sigue
    contando adjudicaciones (una por adjudicatario): cada ganador de un
    acuerdo marco tiene su contrato.

    Las cifras son distintivas a propósito: 4 filas, 3250.00 si se suma por
    fila y 1250.00 si se cuenta una vez por lote."""

    def test_tres_ganadores_de_un_lote_suman_su_importe_una_vez(self, conn):
        comprador = {
            "nif_organo": "Q2801660H", "organo_raw": "ADIF - Presidencia",
            "departamento_codigo": DEPARTAMENTO_SIN_MAPEAR, "departamento_raw": "Adif",
        }
        _sembrar_contratos_a_medida(
            conn,
            [
                {**comprador, "documento_id": "BOE-B-2025-70001", "lote": "1",
                 "nif_adjudicatario": nif, "adjudicatario_raw": f"GANADOR {nif}",
                 "importe_adjudicacion": Decimal("1000.00"),
                 "fila_hash": f"{70_000 + i:064x}"}
                for i, nif in enumerate(("A08435356", "B12345674", "A78053147"))
            ]
            + [
                {**comprador, "documento_id": "BOE-B-2025-70002", "lote": None,
                 "nif_adjudicatario": "A08435356", "adjudicatario_raw": "GANADOR A",
                 "importe_adjudicacion": Decimal("250.00"),
                 "fila_hash": f"{70_010:064x}"}
            ],
        )

        proyectar_organos(conn)

        assert _uno(conn, "SELECT importe_adjudicacion_vigente FROM organo") == Decimal("1250.00")
        assert _uno(conn, "SELECT contratos_vigentes FROM organo") == 4
