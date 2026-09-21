"""La proyección de convocantes: `concesion` vigente -> `convocante` /
`convocante_grafia`.

## De dónde sale la población de cada test

La entrada de la proyección es `concesion` y nada más, así que cada test
siembra sus propias filas vigentes con un INSERT directo -- el mismo
motivo que `tests/db/test_entidades.py` da para no pasar por
`concesiones_versionadas.guardar_concesiones`: trocear en ventanas de un
día mediría la conducción de la unidad 4, no esta proyección.

Los triples no salen de una fixtura de un día porque las dos formas que
esta unidad tiene que vigilar **no tienen instancia natural** en
`tests/fixtures/concesiones_2026-09-03.json`: `nivel2` NULL es 0 de 291 y
0 de 41.170, y un `codigo_invente` en conflicto dentro de un convocante es
0 de 421 y 0 de 48. Son sintéticos a propósito y se dice cuáles lo son.
Las formas que sí son naturales llevan su cifra medida al lado: `nivel3`
NULL es 12 de los 421 convocantes (251 de 41.170 filas), y 66 de los 421
llevan `codigo_invente`.

**Ningún test afirma 421 ni 41.170.** Esas cifras son de enero, se moverán,
y viven en el diseño y en la salida esperada del plan; aquí se afirman
relaciones -- que la cobertura es total sobre la población que el propio
test sembró, que dos grafías de lo mismo son un convocante.
"""

import inspect
from decimal import Decimal

import pytest

from boe_agent.db.convocantes import (
    UMBRAL_MERMA_CONVOCANTES,
    ConvocanteIncoherente,
    Cuota,
    DimensionMenguada,
    DimensionVacia,
    proyectar_convocantes,
)
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/convocantes"
PARSER_VERSION = "test-convocantes"

#: Los triples que se siembran por defecto: `(nivel1, nivel2, nivel3,
#: codigo_invente)`. Incluyen las dos formas frágiles -- un convocante con
#: `nivel3` NULL (12 de los 421 medidos) y otro con `nivel2` NULL (0 de
#: 41.170: sintético) -- porque son justo donde una comparación con `=` en
#: vez de `IS NOT DISTINCT FROM` pasa en vacío.
TRIPLES_MEDIDOS = [
    ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Y", "E00123456"),
    ("ESTADO", "MINISTERIO DE X", "DIRECCION GENERAL DE Z", None),
    ("ESTADO", "MINISTERIO DE X", None, None),
    ("AUTONOMICA", None, "CONSEJERIA DE W", None),
    ("LOCAL", "AYUNTAMIENTO DE MACASTRE", "INTERVENCION", None),
]


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones aplicadas (0001..0012)."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _sembrar_concesiones(conn, triples, veces=1) -> None:
    """Escribe `veces` filas vigentes de `concesion` por cada triple.

    Cada triple es `(nivel1, nivel2, nivel3, codigo_invente)`. Las columnas
    que esta proyección no mira se rellenan con lo mínimo que las CHECK de
    `0007` aceptan: un valor inventado en ellas no cambia nada de lo que se
    afirma aquí."""
    filas = []
    for orden, (nivel1, nivel2, nivel3, codigo) in enumerate(triples):
        for repeticion in range(veces):
            identificador = orden * 1000 + repeticion + 1
            filas.append(
                {
                    "id": identificador,
                    "cod_concesion": f"C{identificador}",
                    "fecha_concesion": "2025-01-15",
                    "fecha_alta": "2025-01-16",
                    "nif_beneficiario": "Q2866001G",
                    "beneficiario_raw": "ENTIDAD BENEFICIARIA",
                    "id_persona": 5_543_201,
                    "importe": Decimal("100.00"),
                    "ayuda_equivalente": Decimal("100.00"),
                    "ayuda_supera_importe": False,
                    "instrumento": 1,
                    "instrumento_raw": "SUBVENCION",
                    "id_convocatoria": 1,
                    "numero_convocatoria": "NC1",
                    "convocatoria": "CONVOCATORIA",
                    "descripcion_cooficial": None,
                    "nivel1": nivel1,
                    "nivel2": nivel2,
                    "nivel3": nivel3,
                    "codigo_invente": codigo,
                    "url_br": None,
                    "tiene_proyecto": False,
                    "content_hash": f"{identificador:064x}",
                    "fila_hash": f"{identificador:064x}",
                    "source_url": SOURCE_URL,
                    "parser_version": PARSER_VERSION,
                }
            )
    columnas = list(filas[0].keys())
    marcadores = ", ".join(f"%({c})s" for c in columnas)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO concesion ({', '.join(columnas)}) "
            f"VALUES ({marcadores})",
            filas,
        )


def _enterrar(conn, condicion: str, parametros=()) -> int:
    """Pone lápida a las versiones vigentes que cumplan `condicion`: es lo
    que hace `concesiones_versionadas` cuando la fuente deja de publicar un
    registro, y la única manera de que un convocante deje de aparecer."""
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE concesion SET valid_to = now() "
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


class TestElTripleCrudoSiempreTieneConvocante:
    def test_cobertura_del_cien_por_cien_por_construccion(self, conn):
        # C1. La `IS NOT DISTINCT FROM` es portante: con `=` esta consulta
        # pasa en vacío justo sobre los convocantes con `nivel3` NULL, que
        # son 12 de los 421 medidos.
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS)
        proyectar_convocantes(conn)
        huerfanas = _uno(
            conn,
            """
            SELECT count(*) FROM concesion c
            WHERE c.valid_to IS NULL AND NOT EXISTS (
              SELECT 1 FROM convocante_grafia g
              WHERE g.nivel1_raw = c.nivel1
                AND g.nivel2_raw IS NOT DISTINCT FROM c.nivel2
                AND g.nivel3_raw IS NOT DISTINCT FROM c.nivel3)
            """,
        )
        assert huerfanas == 0

    def test_la_cobertura_se_publica_con_su_denominador(self, conn):
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS, veces=3)
        resultado = proyectar_convocantes(conn)
        cuota = resultado.cuota_cobertura
        assert (cuota.numerador, cuota.denominador) == (15, 15)
        assert "concesiones vigentes" in cuota.poblacion


class TestLaClaveFundeLasGrafiasYSoloEsas:
    def test_dos_grafias_de_lo_mismo_son_un_convocante_con_dos_grafias(self, conn):
        # Espacios y caja: las dos únicas diferencias que `clave_convocante`
        # funde, y las únicas que hay medición para fundir.
        _sembrar_concesiones(
            conn,
            [
                ("ESTADO", "MINISTERIO DE X", "DIRECCION  GENERAL", None),
                ("estado", "ministerio de x", " direccion general ", None),
            ],
        )
        resultado = proyectar_convocantes(conn)
        assert _uno(conn, "SELECT count(*) FROM convocante") == 1
        assert _uno(conn, "SELECT grafias FROM convocante") == 2
        assert _uno(conn, "SELECT count(*) FROM convocante_grafia") == 2
        assert _uno(conn, "SELECT concesiones_vigentes FROM convocante") == 2
        assert resultado.convocantes_nuevos == 1

    def test_dos_organismos_distintos_no_se_funden(self, conn):
        # Ni acentos ni puntuación ni orden de palabras: `ALAMO, EL` y
        # `EL ALAMO` son dos topónimos y se quedan en dos convocantes.
        _sembrar_concesiones(
            conn,
            [
                ("LOCAL", "AYUNTAMIENTOS", "ÁLAMO, EL", None),
                ("LOCAL", "AYUNTAMIENTOS", "EL ALAMO", None),
            ],
        )
        proyectar_convocantes(conn)
        assert _uno(conn, "SELECT count(*) FROM convocante") == 2

    def test_un_nivel_ausente_no_es_un_nivel_vacio(self, conn):
        # `(n1, n2, NULL)` y `(n1, n2, 'X')` son dos convocantes: el
        # separador de ausencia los distingue, no los funde.
        _sembrar_concesiones(
            conn,
            [
                ("ESTADO", "MINISTERIO DE X", None, None),
                ("ESTADO", "MINISTERIO DE X", "X", None),
            ],
        )
        proyectar_convocantes(conn)
        assert _uno(conn, "SELECT count(*) FROM convocante") == 2


class TestCodigoInvente:
    def test_se_conserva_cuando_todas_las_filas_coinciden(self, conn):
        # 66 de los 421 convocantes medidos lo llevan (15,68 %); los demás
        # lo dejan a NULL y nada depende de él.
        _sembrar_concesiones(
            conn,
            [("ESTADO", "MINISTERIO DE X", "DG Y", "E00123456")],
            veces=4,
        )
        proyectar_convocantes(conn)
        assert _uno(conn, "SELECT codigo_invente FROM convocante") == "E00123456"

    def test_una_fila_sin_codigo_no_borra_el_de_sus_hermanas(self, conn):
        _sembrar_concesiones(
            conn,
            [
                ("ESTADO", "MINISTERIO DE X", "DG Y", "E00123456"),
                ("estado", "ministerio de x", "dg y", None),
            ],
        )
        proyectar_convocantes(conn)
        assert _uno(conn, "SELECT codigo_invente FROM convocante") == "E00123456"

    def test_dos_valores_distintos_no_se_arbitran_se_rechazan(self, conn):
        # C5. Medido: 0 de 421 y 0 de 48. Sintético a propósito, y el
        # umbral es "cualquier desacuerdo" porque no hay distribución
        # sobre la que calibrar otra cosa.
        _sembrar_concesiones(
            conn,
            [
                ("ESTADO", "MINISTERIO DE X", "DG Y", "E00123456"),
                ("estado", "ministerio de x", "dg y", "E00999999"),
            ],
        )
        with pytest.raises(ConvocanteIncoherente) as excinfo:
            proyectar_convocantes(conn)
        mensaje = str(excinfo.value)
        assert "E00123456" in mensaje and "E00999999" in mensaje
        assert "no se arbitra" in mensaje

    def test_un_rechazo_no_deja_nada_escrito(self, conn):
        _sembrar_concesiones(
            conn,
            [
                ("ESTADO", "MINISTERIO DE X", "DG Y", "E00123456"),
                ("estado", "ministerio de x", "dg y", "E00999999"),
                ("LOCAL", "AYUNTAMIENTO DE MACASTRE", "INTERVENCION", None),
            ],
        )
        with pytest.raises(ConvocanteIncoherente):
            proyectar_convocantes(conn)
        assert _uno(conn, "SELECT count(*) FROM convocante") == 0
        assert _uno(conn, "SELECT count(*) FROM convocante_grafia") == 0


class TestNuncaBorra:
    def test_un_convocante_que_deja_de_aparecer_conserva_su_fila_a_cero(self, conn):
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS, veces=10)
        proyectar_convocantes(conn)
        conn.commit()

        enterradas = _enterrar(conn, "nivel1 = %s", ("LOCAL",))
        assert enterradas == 10
        proyectar_convocantes(conn)

        fila = _uno(
            conn,
            "SELECT concesiones_vigentes FROM convocante WHERE nivel1 = 'local'",
        )
        assert fila == 0
        assert _uno(conn, "SELECT count(*) FROM convocante") == len(TRIPLES_MEDIDOS)

    def test_conserva_tambien_sus_grafias(self, conn):
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS, veces=10)
        proyectar_convocantes(conn)
        conn.commit()
        antes = _uno(conn, "SELECT count(*) FROM convocante_grafia")

        _enterrar(conn, "nivel1 = %s", ("LOCAL",))
        proyectar_convocantes(conn)

        assert _uno(conn, "SELECT count(*) FROM convocante_grafia") == antes
        veces = _uno(
            conn,
            "SELECT veces FROM convocante_grafia WHERE nivel1_raw = 'LOCAL'",
        )
        assert veces == 0


class TestLasGuardas:
    def test_una_proyeccion_vacia_es_un_error(self, conn):
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS, veces=10)
        proyectar_convocantes(conn)
        conn.commit()

        _enterrar(conn, "TRUE")
        with pytest.raises(DimensionVacia) as excinfo:
            proyectar_convocantes(conn)
        mensaje = str(excinfo.value)
        assert "50" in mensaje
        assert "convocantes vigentes" in mensaje
        assert _uno(conn, "SELECT sum(concesiones_vigentes) FROM convocante") == 50

    def test_una_merma_por_debajo_del_umbral_se_rechaza_entera(self, conn):
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS, veces=10)
        proyectar_convocantes(conn)
        conn.commit()

        # 40 de 50 enterradas: quedan 10, el 20 % -- por debajo del 80 %.
        supervivientes = 50 - _enterrar(conn, "nivel1 <> %s", ("LOCAL",))
        assert supervivientes == 10

        with pytest.raises(DimensionMenguada) as excinfo:
            proyectar_convocantes(conn)
        mensaje = str(excinfo.value)
        assert "10" in mensaje and "50" in mensaje
        assert "convocantes vigentes" in mensaje
        assert f"{UMBRAL_MERMA_CONVOCANTES:.0%}" in mensaje
        assert _uno(conn, "SELECT sum(concesiones_vigentes) FROM convocante") == 50

    def test_una_merma_por_encima_del_umbral_se_aplica(self, conn):
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS, veces=10)
        proyectar_convocantes(conn)
        conn.commit()

        # 5 de 50: el 90 % sobrevive, muy por encima del umbral.
        assert _enterrar(conn, "nivel1 = %s AND id %% 1000 <= 5", ("LOCAL",)) == 5
        proyectar_convocantes(conn)
        assert _uno(conn, "SELECT sum(concesiones_vigentes) FROM convocante") == 45

    def test_no_hay_bandera_para_saltarse_la_guarda(self, conn):
        assert "forzar" not in inspect.signature(proyectar_convocantes).parameters


class TestEsRecomputable:
    def test_dos_pasadas_seguidas_no_mueven_ningun_id(self, conn):
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS, veces=3)
        proyectar_convocantes(conn)
        conn.commit()
        antes = _todo(conn, "SELECT id, clave FROM convocante ORDER BY clave")

        proyectar_convocantes(conn)
        despues = _todo(conn, "SELECT id, clave FROM convocante ORDER BY clave")
        assert antes == despues

    def test_la_segunda_pasada_no_cambia_ningun_recuento(self, conn):
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS, veces=3)
        proyectar_convocantes(conn)
        conn.commit()
        consulta = (
            "SELECT clave, concesiones_vigentes, ayuda_equivalente_vigente, "
            "grafias FROM convocante ORDER BY clave"
        )
        antes = _todo(conn, consulta)

        segundo = proyectar_convocantes(conn)
        assert _todo(conn, consulta) == antes
        assert segundo.convocantes_nuevos == 0
        assert segundo.grafias_nuevas == 0


class TestLasCuotasLlevanDenominador:
    def test_cada_cuota_nombra_su_poblacion(self, conn):
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS, veces=2)
        resultado = proyectar_convocantes(conn)

        # 1 de los 5 convocantes sembrados lleva `codigo_invente`; el
        # denominador son convocantes, no concesiones -- 1/5 y 1/10 son
        # dos afirmaciones distintas.
        codigo = resultado.cuota_con_codigo_invente
        assert (codigo.numerador, codigo.denominador) == (1, 5)
        assert "convocantes vigentes" in codigo.poblacion

        cobertura = resultado.cuota_cobertura
        assert (cobertura.numerador, cobertura.denominador) == (10, 10)
        assert "concesiones vigentes" in cobertura.poblacion

        varias = resultado.cuota_con_varias_grafias
        assert (varias.numerador, varias.denominador) == (0, 5)
        assert "convocantes vigentes" in varias.poblacion

    def test_una_poblacion_vacia_da_none_y_no_cero(self, conn):
        assert Cuota(0, 0, "ninguna población").porcentaje is None
        assert Cuota(1, 2, "media").porcentaje == 50.0
