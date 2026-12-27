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
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

from boe_agent.db import convocantes
from boe_agent.db.convocantes import (
    CLAVE_DE_CANDADO,
    POBLACION_CONVOCANTES,
    UMBRAL_MERMA_CONVOCANTES,
    Cuota,
    DimensionMenguada,
    DimensionVacia,
    proyectar_convocantes,
)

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
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0012)."""
    return conexion_migrada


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


def _otra_conexion(conn, dsn_contenedor):
    """Una segunda conexión a la MISMA base que `conn`, para reproducir las
    costuras de concurrencia del candado."""
    partes = urlsplit(dsn_contenedor)
    return psycopg.connect(urlunsplit(partes._replace(path=f"/{conn.info.dbname}")))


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


class TestUnCaracterDeControlNoParaLaDimension:
    """BDNS publica tabuladores y saltos de línea en otros textos
    (`hechos-medidos.md`), y JSON admite cualquier carácter de control. Ningún
    nivel los trae todavía, así que estos son sintéticos."""

    @pytest.mark.parametrize("nivel", range(3), ids=["nivel1", "nivel2", "nivel3"])
    @pytest.mark.parametrize(
        "caracter", ["\t", "\n", "\r", "\x01"], ids=["tab", "lf", "cr", "soh"]
    )
    def test_se_escribe_tal_cual_y_su_concesion_encuentra_su_convocante(
        self, conn, nivel, caracter
    ):
        triple = ["ESTADO", "MINISTERIO", "DIRECCION"]
        triple[nivel] = f"{triple[nivel]}{caracter}X"
        _sembrar_concesiones(conn, [(*triple, None)])

        proyectar_convocantes(conn)

        assert _todo(
            conn, "SELECT nivel1_raw, nivel2_raw, nivel3_raw FROM convocante_grafia"
        ) == [tuple(triple)]
        # La vista une por el triple crudo: una grafía escrita sin el carácter
        # dejaría esta concesión sin convocante.
        assert _uno(
            conn,
            "SELECT count(*) FROM v_concesion_rollup WHERE convocante_id IS NULL",
        ) == 0

    def test_un_tabulador_y_un_espacio_son_el_mismo_convocante(self, conn):
        _sembrar_concesiones(
            conn,
            [
                ("ESTADO", "MINISTERIO\tDE X", None, None),
                ("ESTADO", "MINISTERIO DE X", None, None),
            ],
        )
        proyectar_convocantes(conn)
        assert _uno(conn, "SELECT count(*) FROM convocante") == 1
        assert _uno(conn, "SELECT count(*) FROM convocante_grafia") == 2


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

    def test_un_convocante_con_dos_codigos_se_escribe_sin_codigo_y_los_demas_con_el_suyo(
        self, conn
    ):
        # C5. Medido: 0 de 421 y 0 de 48. Sintético a propósito. Elegir uno
        # de los dos publicaría un puente hacia INVENTE que nadie ha
        # comprobado, y parar la dimensión entera costaba más que la fila.
        _sembrar_concesiones(
            conn,
            [
                ("ESTADO", "MINISTERIO DE X", "DG Y", "E00123456"),
                ("estado", "ministerio de x", "dg y", "E00999999"),
                ("LOCAL", "AYUNTAMIENTO DE MACASTRE", "INTERVENCION", "L01000001"),
            ],
        )
        resultado = proyectar_convocantes(conn)
        assert _todo(
            conn,
            "SELECT nivel1, codigo_invente FROM convocante ORDER BY nivel1",
        ) == [("estado", None), ("local", "L01000001")]
        # Las dos grafías del conflictivo siguen a la vista.
        assert _uno(
            conn,
            "SELECT count(*) FROM convocante_grafia g "
            "JOIN convocante c ON c.id = g.convocante_id WHERE c.nivel1 = 'estado'",
        ) == 2
        assert resultado.incoherentes == (
            ("estado / ministerio de x / dg y", ("E00123456", "E00999999")),
        )
        assert resultado.cuota_incoherentes == Cuota(1, 2, POBLACION_CONVOCANTES)
        # La cuota cuenta los códigos escritos: baja uno por conflicto.
        assert resultado.cuota_con_codigo_invente.numerador == 1

    def test_un_convocante_con_un_solo_codigo_no_es_incoherente(self, conn):
        _sembrar_concesiones(
            conn,
            [
                ("ESTADO", "MINISTERIO DE X", "DG Y", "E00123456"),
                ("estado", "ministerio de x", "dg y", "E00123456"),
            ],
        )
        resultado = proyectar_convocantes(conn)
        assert resultado.incoherentes == ()
        assert resultado.cuota_incoherentes == Cuota(0, 1, POBLACION_CONVOCANTES)
        assert resultado.cuota_con_codigo_invente.numerador == 1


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

    def test_no_hay_bandera_para_saltarse_la_guarda(self):
        # La lista entera de parámetros, no la ausencia de un nombre: una
        # bandera puede llamarse `forzar`, `saltar_guarda` o `**opciones`.
        # El precio es que un parámetro inocuo también pone esto en rojo, y
        # quien lo añada tiene que venir aquí a decir que no salta ninguna
        # guarda.
        assert list(inspect.signature(proyectar_convocantes).parameters) == ["conn"]


class TestElCandadoYLaTransaccion:
    def test_la_proyeccion_toma_un_candado_de_transaccion(self, conn, dsn_contenedor):
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS)
        proyectar_convocantes(conn)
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
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS)
        proyectar_convocantes(conn)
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

    def test_sin_transaccion_del_llamante_no_proyecta(self, conn):
        conn.autocommit = True
        with pytest.raises(ValueError) as excinfo:
            proyectar_convocantes(conn)
        assert "autocommit" in str(excinfo.value)


class TestElSuperviviente:
    def test_todos_los_convocantes_presentes_pero_hundidos_es_una_merma(self, conn):
        # Los 5 convocantes de TRIPLES_MEDIDOS siguen apareciendo -- cada
        # uno conserva una fila viva --, pero pierden 9 de cada 10: la
        # dimensión sigue "completa" en claves y hundida en recuentos.
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS, veces=10)
        proyectar_convocantes(conn)
        conn.commit()

        enterradas = _enterrar(conn, "id %% 1000 > 1")
        assert enterradas == 45

        with pytest.raises(DimensionMenguada) as excinfo:
            proyectar_convocantes(conn)
        assert "5" in str(excinfo.value) and "50" in str(excinfo.value)
        assert _uno(conn, "SELECT sum(concesiones_vigentes) FROM convocante") == 50


class TestElDineroEsDecimal:
    def test_mil_centimos_no_arrastran_error_de_coma_flotante(self, conn):
        # 1.000 filas de 0,01 de la MISMA grafía normalizada pero con una
        # cantidad DISTINTA de espacios interiores -- así el `GROUP BY` de
        # SQL no las junta antes de que el pliegue de Python las sume, que
        # es donde vive la acumulación en coma flotante. `sum(0.01 * 1000)`
        # en `float` se queda en 9,999999999999831, no en 10,00: un error
        # bien por debajo del redondeo de 15 dígitos que hace `numeric`.
        grafias_raw = [f"DG{' ' * (k + 1)}Y" for k in range(1000)]
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO concesion (id, cod_concesion, fecha_concesion, "
                "  fecha_alta, nif_beneficiario, beneficiario_raw, "
                "  id_persona, importe, ayuda_equivalente, "
                "  ayuda_supera_importe, instrumento, instrumento_raw, "
                "  id_convocatoria, numero_convocatoria, convocatoria, "
                "  descripcion_cooficial, nivel1, nivel2, nivel3, "
                "  codigo_invente, url_br, tiene_proyecto, content_hash, "
                "  fila_hash, source_url, parser_version) "
                "VALUES (%(id)s, %(cod)s, '2025-01-15', '2025-01-16', "
                "  'Q2866001G', 'ENTIDAD BENEFICIARIA', 5543201, 0.01, "
                "  0.01, FALSE, 1, 'SUBVENCION', 1, 'NC1', 'CONVOCATORIA', "
                "  NULL, 'ESTADO', 'MINISTERIO DE X', %(nivel3)s, NULL, "
                "  NULL, FALSE, %(hash)s, %(hash)s, %(url)s, %(version)s)",
                [
                    {
                        "id": i,
                        "cod": f"C{i}",
                        "nivel3": nivel3,
                        "hash": f"{i:064x}",
                        "url": SOURCE_URL,
                        "version": PARSER_VERSION,
                    }
                    for i, nivel3 in enumerate(grafias_raw, start=1)
                ],
            )
        proyectar_convocantes(conn)
        assert _uno(conn, "SELECT count(*) FROM convocante") == 1
        assert _uno(
            conn, "SELECT ayuda_equivalente_vigente FROM convocante"
        ) == Decimal("10.00")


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


class TestElUpsertActualizaLoQueCambio:
    def test_la_segunda_pasada_mueve_codigo_grafias_concesiones_y_ayuda(self, conn):
        _sembrar_concesiones(
            conn, [("ESTADO", "MINISTERIO DE X", "DG Y", None)], veces=20
        )
        conn.execute(
            "INSERT INTO concesion (id, cod_concesion, fecha_concesion, "
            "  fecha_alta, nif_beneficiario, beneficiario_raw, id_persona, "
            "  importe, ayuda_equivalente, ayuda_supera_importe, instrumento, "
            "  instrumento_raw, id_convocatoria, numero_convocatoria, "
            "  convocatoria, descripcion_cooficial, nivel1, nivel2, nivel3, "
            "  codigo_invente, url_br, tiene_proyecto, content_hash, "
            "  fila_hash, source_url, parser_version) "
            "VALUES (9000, 'C9000', '2025-01-15', '2025-01-16', 'Q2866001G', "
            "  'ENTIDAD BENEFICIARIA', 5543201, 100.00, 100.00, FALSE, 1, "
            "  'SUBVENCION', 1, 'NC1', 'CONVOCATORIA', NULL, 'LOCAL', "
            "  'AYUNTAMIENTO DE MACASTRE', 'INTERVENCION', NULL, NULL, FALSE, "
            f"  '{9000:064x}', '{9000:064x}', %s, %s)",
            (SOURCE_URL, PARSER_VERSION),
        )
        proyectar_convocantes(conn)
        conn.commit()

        # `codigo_invente` donde antes no había ninguno.
        conn.execute(
            "UPDATE concesion SET codigo_invente = %s "
            "WHERE nivel1 = 'ESTADO' AND valid_to IS NULL",
            ("E00123456",),
        )
        # Una segunda grafía cruda del mismo triple normalizado.
        conn.execute(
            "INSERT INTO concesion (id, cod_concesion, fecha_concesion, "
            "  fecha_alta, nif_beneficiario, beneficiario_raw, id_persona, "
            "  importe, ayuda_equivalente, ayuda_supera_importe, instrumento, "
            "  instrumento_raw, id_convocatoria, numero_convocatoria, "
            "  convocatoria, descripcion_cooficial, nivel1, nivel2, nivel3, "
            "  codigo_invente, url_br, tiene_proyecto, content_hash, "
            "  fila_hash, source_url, parser_version) "
            "VALUES (9001, 'C9001', '2025-01-15', '2025-01-16', 'Q2866001G', "
            "  'ENTIDAD BENEFICIARIA', 5543201, 100.00, 100.00, FALSE, 1, "
            "  'SUBVENCION', 1, 'NC1', 'CONVOCATORIA', NULL, 'estado', "
            "  'ministerio de x', 'dg y', 'E00123456', NULL, FALSE, "
            f"  '{9001:064x}', '{9001:064x}', %s, %s)",
            (SOURCE_URL, PARSER_VERSION),
        )
        # Se entierra entero al pagador LOCAL.
        assert _enterrar(conn, "nivel1 = %s", ("LOCAL",)) == 1

        proyectar_convocantes(conn)

        assert _uno(
            conn, "SELECT codigo_invente FROM convocante WHERE nivel1 = 'estado'"
        ) == "E00123456"
        assert _uno(
            conn, "SELECT grafias FROM convocante WHERE nivel1 = 'estado'"
        ) == 2
        assert _uno(
            conn,
            "SELECT concesiones_vigentes FROM convocante WHERE nivel1 = 'estado'",
        ) == 21
        assert _uno(
            conn,
            "SELECT ayuda_equivalente_vigente FROM convocante WHERE nivel1 = 'estado'",
        ) == Decimal("2100.00")
        assert _uno(
            conn,
            "SELECT concesiones_vigentes FROM convocante WHERE nivel1 = 'local'",
        ) == 0
        assert _uno(
            conn,
            "SELECT ayuda_equivalente_vigente FROM convocante WHERE nivel1 = 'local'",
        ) == Decimal("0")


class TestElDenominadorDeCoberturaEsIndependiente:
    def test_filas_huerfanas_del_agregado_bajan_la_cuota_por_debajo_del_cien_por_cien(
        self, conn, monkeypatch
    ):
        # `nivel3` NULL es una de las dos formas frágiles que TRIPLES_MEDIDOS
        # siembra a propósito: si el agregado las pierde por el camino, un
        # denominador que comparta fuente con el numerador nunca podría
        # notarlo -- las dos cifras bajarían juntas y la cuota seguiría en
        # el 100 %.
        _sembrar_concesiones(conn, TRIPLES_MEDIDOS, veces=2)
        original = convocantes._agregado_de_l1

        def agregado_sin_nivel3_nulo(conn):
            return [fila for fila in original(conn) if fila[2] is not None]

        monkeypatch.setattr(convocantes, "_agregado_de_l1", agregado_sin_nivel3_nulo)

        resultado = proyectar_convocantes(conn)
        cuota = resultado.cuota_cobertura
        assert cuota.numerador < cuota.denominador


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
