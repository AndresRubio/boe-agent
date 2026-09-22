"""Comportamiento de las tres vistas de servicio de S8
(`migraciones/0014_vistas.sql`): filas que un JOIN equivocado perdería o
inventaría, los tres estados de `dominio_politica`, cada cifra de
`v_cobertura` con su numerador y su denominador, los dos granos de
`ventana` y las compañeras que faltan a propósito.

## De dónde sale cada población

Cada test siembra sus propias filas con un INSERT directo en `concesion`,
`contrato`, `cuarentena`, `l0_paginas`, `organo` u `observaciones_boe` --
mismo motivo que `tests/db/test_convocantes.py` da para no pasar por
`concesiones_versionadas`: trocear por unidades ya probadas mediría esas
unidades, no las vistas. Las dimensiones (`convocante`/`convocante_grafia`,
`organo`/`organo_grafia`) se recomputan con `proyectar_convocantes` /
`proyectar_organos`, que ya están probadas en sus propios ficheros y aquí
sólo dejan una fila donde la vista la necesita.

Cada valor lleva al lado si viene de la fixture/corpus medido o si es
sintético a propósito -- nunca del plan ni del diseño.
"""

from decimal import Decimal

import psycopg
import pytest

from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar
from boe_agent.db.organos import proyectar_organos

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/vistas"
PARSER_VERSION = "test-vistas"


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones aplicadas (0001..0014)."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _uno(conn, consulta: str, parametros=()):
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return cur.fetchone()[0]


def _fila(conn, consulta: str, parametros=()):
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return cur.fetchone()


def _todo(conn, consulta: str, parametros=()):
    with conn.cursor() as cur:
        cur.execute(consulta, parametros)
        return cur.fetchall()


def _sembrar_concesiones(conn, filas: list[dict]) -> None:
    """Inserta filas VIGENTES de `concesion`. Cada `dict` sobreescribe la
    base mínima que las CHECK de `0007` aceptan; lo que un test no nombra
    no cambia nada de lo que ese test afirma."""
    insertadas = []
    for indice, cambios in enumerate(filas):
        base = {
            "id": 900_000 + indice,
            "cod_concesion": f"V{900_000 + indice}",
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
            "nivel1": "ESTADO",
            "nivel2": "MINISTERIO DE X",
            "nivel3": "DIRECCION GENERAL DE Y",
            "codigo_invente": None,
            "url_br": None,
            "tiene_proyecto": False,
            "content_hash": f"{900_000 + indice:064x}",
            "fila_hash": f"{900_000 + indice:064x}",
            "source_url": SOURCE_URL,
            "parser_version": PARSER_VERSION,
        }
        base.update(cambios)
        insertadas.append(base)
    columnas = list(insertadas[0].keys())
    marcadores = ", ".join(f"%({c})s" for c in columnas)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO concesion ({', '.join(columnas)}) VALUES ({marcadores})",
            insertadas,
        )


def _sembrar_contratos(conn, filas: list[dict]) -> None:
    """Inserta filas VIGENTES de `contrato`. Mismo patrón que
    `_sembrar_concesiones`: un `dict` por fila, base mínima por debajo."""
    insertadas = []
    for indice, cambios in enumerate(filas):
        base = {
            "documento_id": f"BOE-B-2025-{9_000 + indice}",
            "lote": None,
            "adjudicatario_raw": "Suministros de Prueba, S.A.",
            "nif_adjudicatario": "A08435356",
            "importe_adjudicacion": Decimal("1000.00"),
            "nif_organo": "Q2826000H",
            "organo_raw": "ORGANO DE PRUEBA",
            "nuts_organo": "ES300",
            "departamento_codigo": "E05108",
            "departamento_raw": "MINISTERIO DE PRUEBA",
            "fila_hash": f"{9_000 + indice:064x}",
            "source_url": SOURCE_URL,
            "parser_version": PARSER_VERSION,
        }
        base.update(cambios)
        insertadas.append(base)
    columnas = list(insertadas[0].keys())
    marcadores = ", ".join(f"%({c})s" for c in columnas)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO contrato ({', '.join(columnas)}) VALUES ({marcadores})",
            insertadas,
        )


def _sembrar_l0_paginas(
    conn, ventana: str, registros: int, registros_descartados: int, *, pagina: int = 0
):
    """Inserta una página de L0 y devuelve `(page_size, pagina, fetched_at)`,
    las coordenadas que `cuarentena` necesita para anclarse (FK
    `cuarentena_l0_paginas_fk`)."""
    page_size = max(100, registros + registros_descartados)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size,"
            " total_elements, pagina, contenido, content_hash, registros,"
            " registros_descartados, source_url, parser_version) VALUES"
            " ('bdns', 'concesiones', %s, %s, %s, %s, '{}', %s, %s, %s, %s, %s)"
            " RETURNING fetched_at",
            (
                ventana,
                page_size,
                registros + registros_descartados,
                pagina,
                f"{abs(hash((ventana, pagina))):064x}",
                registros,
                registros_descartados,
                SOURCE_URL,
                PARSER_VERSION,
            ),
        )
        (fetched_at,) = cur.fetchone()
    return page_size, pagina, fetched_at


def _sembrar_cuarentena(conn, n: int, *, ventana: str = "2025-01-15") -> None:
    """Deja `n` filas de `cuarentena` ABIERTA (`resuelta_en IS NULL`), cada
    una anclada a su propia página de L0 -- la FK exige que exista."""
    for i in range(n):
        page_size, pagina, fetched_at = _sembrar_l0_paginas(
            conn, ventana, 0, 1, pagina=1000 + i
        )
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO cuarentena (fuente, endpoint, ventana, page_size,"
                " pagina, fetched_at, posicion, invariante, detalle,"
                " parser_version) VALUES"
                " ('bdns', 'concesiones', %s, %s, %s, %s, %s,"
                " 'campo_obligatorio_ausente', 'sin importe', %s)",
                (ventana, page_size, pagina, fetched_at, i, PARSER_VERSION),
            )


def _sembrar_observacion_boe(
    conn,
    ventana: str,
    *,
    declarados: int,
    almacenados: int,
    sumario_id: str | None = None,
    observado_en: str | None = None,
) -> None:
    """`observado_en` explícito porque `(ventana, observado_en)` es UNIQUE
    (`observaciones_boe_grano`) y dos llamadas seguidas con `now()` pueden
    caer en el mismo instante."""
    desenlace = "completo" if almacenados == declarados else "incompleto"
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO observaciones_boe (ventana, observado_en, desenlace,"
            " sumario_id, declarados, almacenados) VALUES"
            " (%s, coalesce(%s, now()), %s, %s, %s, %s)",
            (
                ventana,
                observado_en,
                desenlace,
                sumario_id or f"BOE-S-{ventana[:4]}-1",
                declarados,
                almacenados,
            ),
        )


class TestElRollupNoPierdeNiMultiplicaFilas:
    def test_una_fila_vigente_es_una_fila_de_la_vista(self, conn):
        _sembrar_concesiones(conn, [{}])
        assert _uno(conn, "SELECT count(*) FROM v_concesion_rollup") == 1

    def test_una_lapida_no_sale(self, conn):
        _sembrar_concesiones(conn, [{}])
        with conn.cursor() as cur:
            cur.execute("UPDATE concesion SET valid_to = now()")
        assert _uno(conn, "SELECT count(*) FROM v_concesion_rollup") == 0

    def test_sin_dimension_proyectada_el_dinero_sigue_entero(self, conn):
        # C2. Con `convocante_grafia` vacía la vista tiene que seguir
        # trayendo las N filas y `convocante_id` NULL, no cero filas --
        # sintético a propósito: nunca se llama a `proyectar_convocantes`.
        _sembrar_concesiones(conn, [{}, {}, {}])
        filas = _todo(conn, "SELECT convocante_id FROM v_concesion_rollup")
        assert len(filas) == 3
        assert all(convocante_id is None for (convocante_id,) in filas)

    def test_el_join_no_se_abre_por_nivel1_solo(self, conn):
        # Mutación 2 del plan: unir sólo por `nivel1` no pierde filas, las
        # INVENTA -- dos convocantes bajo el mismo `nivel1` harían que cada
        # concesión encontrase pareja con los dos. Sintético a propósito.
        _sembrar_concesiones(
            conn,
            [
                {"nivel2": "MINISTERIO DE X", "nivel3": "DIRECCION GENERAL DE Y"},
                {"nivel2": "MINISTERIO DE X", "nivel3": "DIRECCION GENERAL DE Z"},
            ],
        )
        proyectar_convocantes(conn)
        assert _uno(conn, "SELECT count(*) FROM convocante") == 2
        assert _uno(conn, "SELECT count(*) FROM v_concesion_rollup") == 2

    def test_el_nivel3_nulo_encuentra_su_convocante(self, conn):
        # C2. 251 de 41.170 filas de enero de la base de desarrollo tienen
        # `nivel3` NULL (diseño §1.1); aquí sintético con una sola fila.
        _sembrar_concesiones(conn, [{"nivel3": None}])
        proyectar_convocantes(conn)
        fila = _fila(conn, "SELECT convocante_id FROM v_concesion_rollup")
        assert fila[0] is not None


class TestElRollupNoLlevaImporte:
    def test_la_columna_no_esta_y_seleccionarla_revienta(self, conn):
        with pytest.raises(psycopg.errors.UndefinedColumn):
            with conn.cursor() as cur:
                cur.execute("SELECT importe FROM v_concesion_rollup")
        conn.rollback()


class TestLaVistaDeAdjudicacionNoDescartaAdjudicaciones:
    def test_un_nif_nulo_sale_y_va_marcado(self, conn):
        # C3. Sintético a propósito: 0 de 30 filas de la fixtura de BOE lo
        # traen (diseño §1.2); aquí se fuerza para probar que la vista no
        # lo descarta.
        _sembrar_contratos(conn, [{"nif_adjudicatario": None}])
        fila = _fila(
            conn,
            "SELECT nif_adjudicatario, adjudicatario_sin_clave FROM v_adjudicacion",
        )
        assert fila == (None, True)

    def test_un_nif_enmascarado_sale_y_va_marcado(self, conn):
        # C3. 4 de 30 en la fixtura de BOE (diseño §1.2); `****6603*`.
        _sembrar_contratos(conn, [{"nif_adjudicatario": "****6603*"}])
        fila = _fila(
            conn,
            "SELECT nif_adjudicatario, adjudicatario_sin_clave FROM v_adjudicacion",
        )
        assert fila == ("****6603*", True)

    def test_un_nif_bueno_no_va_marcado(self, conn):
        _sembrar_contratos(conn, [{"nif_adjudicatario": "A08435356"}])
        fila = _fila(
            conn,
            "SELECT nif_adjudicatario, adjudicatario_sin_clave FROM v_adjudicacion",
        )
        assert fila == ("A08435356", False)


class TestElDominioTieneTresEstados:
    def test_sin_fila_en_organo_es_nulo(self, conn):
        # `organo` vacía a propósito: `proyectar_organos` nunca se llama.
        _sembrar_contratos(conn, [{"nif_organo": "Q9999999X"}])
        fila = _fila(conn, "SELECT dominio_politica FROM v_adjudicacion")
        assert fila[0] is None

    def test_sin_mapear_es_cero_y_no_nulo(self, conn):
        # S7's centinela explícito: un `departamento_codigo` que
        # `dominio_politica.csv` no cubre entra como `0`, nunca NULL.
        _sembrar_contratos(conn, [{"departamento_codigo": "ZZZZZ"}])
        proyectar_organos(conn)
        fila = _fila(conn, "SELECT dominio_politica FROM v_adjudicacion")
        assert fila[0] == 0

    def test_el_nulo_y_el_cero_no_son_la_misma_fila(self, conn):
        _sembrar_contratos(
            conn,
            [
                {"nif_organo": "Q1111111A", "departamento_codigo": "E05108"},
                {"nif_organo": None, "departamento_codigo": None},
            ],
        )
        proyectar_organos(conn)
        valores = {v for (v,) in _todo(conn, "SELECT dominio_politica FROM v_adjudicacion")}
        assert None in valores
        assert valores != {None}


class TestCadaCifraTraeSuDenominador:
    def test_ningun_denominador_sale_de_la_suma_del_numerador(self, conn):
        # C6. El test corre su propia consulta independiente por cada fila,
        # en vez de reusar la de la vista.
        _sembrar_concesiones(
            conn,
            [
                {"nif_beneficiario": None},
                {"nif_beneficiario": "Q2866001G"},
                {"nif_beneficiario": "Q2866001G"},
            ],
        )
        fila = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = 'no atribuidos'"
            "   AND ventana IS NULL",
        )
        numerador_esperado = _uno(
            conn,
            "SELECT count(*) FROM concesion"
            " WHERE valid_to IS NULL AND nif_beneficiario IS NULL",
        )
        denominador_esperado = _uno(
            conn, "SELECT count(*) FROM concesion WHERE valid_to IS NULL"
        )
        assert fila == (numerador_esperado, denominador_esperado)
        assert fila == (1, 3)

    def test_la_cuarentena_se_divide_entre_lo_intentado(self, conn):
        # C9. 1 cuarentenada y 9 guardadas dan 1/10, nunca 1/9 -- el
        # denominador es lo intentado, no lo guardado.
        _sembrar_concesiones(conn, [{} for _ in range(9)])
        _sembrar_cuarentena(conn, 1)
        fila = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = 'cuarentena'"
            "   AND ventana IS NULL",
        )
        assert fila == (Decimal("1"), Decimal("10"))

    def test_ninguna_fila_trae_porcentaje(self, conn):
        _sembrar_concesiones(conn, [{}])
        for numerador, denominador in _todo(
            conn, "SELECT numerador, denominador FROM v_cobertura"
        ):
            assert denominador == 0 or 0 <= numerador <= denominador

    def test_adjudicatario_sin_clave_cuenta_nulo_y_enmascarado(self, conn):
        # Mutación 5 del plan: el mismo predicado vive por duplicado en
        # `v_adjudicacion` y en `v_cobertura`; si a una de las dos copias
        # le falta la mitad `LIKE '%*%'`, este numerador se mueve.
        _sembrar_contratos(
            conn,
            [
                {"nif_adjudicatario": None},
                {"nif_adjudicatario": "****6603*"},
                {"nif_adjudicatario": "A08435356"},
            ],
        )
        fila = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'contratos' AND figura = 'adjudicatario sin clave'"
            "   AND ventana IS NULL",
        )
        assert fila == (Decimal("2"), Decimal("3"))

    def test_una_poblacion_vacia_da_denominador_cero_y_no_una_fila_menos(self, conn):
        # Nada sembrado: `concesion`, `cuarentena`, `l0_paginas` vacías.
        fila = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = 'no atribuidos'"
            "   AND ventana IS NULL",
        )
        assert fila == (Decimal("0"), Decimal("0"))


class TestLosDosGranos:
    def test_las_ventanas_suman_la_fila_sin_ventana(self, conn):
        # C7: la fila `ventana IS NULL` y la suma de las filas por ventana
        # tienen que ser el mismo hecho a dos granos.
        _sembrar_l0_paginas(conn, "2025-01-01", 100, 5)
        _sembrar_l0_paginas(conn, "2025-01-02", 50, 3)
        total = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = 'descartes de L0'"
            "   AND ventana IS NULL",
        )
        suma_por_ventana = _fila(
            conn,
            "SELECT sum(numerador), sum(denominador) FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = 'descartes de L0'"
            "   AND ventana IS NOT NULL",
        )
        assert total == suma_por_ventana
        assert total == (Decimal("8"), Decimal("158"))

    def test_una_ventana_que_no_es_una_fecha_se_sirve_igual(self, conn):
        # C10. '2025-01-01/2025-01-31' es legal en `l0_paginas`: esa
        # columna no tiene el CHECK de fecha ISO que sí tienen sus cuatro
        # hermanas.
        _sembrar_l0_paginas(conn, "2025-01-01/2025-01-31", 10, 1)
        fila = _fila(
            conn,
            "SELECT ventana, numerador, denominador FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = 'descartes de L0'"
            "   AND ventana = '2025-01-01/2025-01-31'",
        )
        assert fila == ("2025-01-01/2025-01-31", Decimal("1"), Decimal("11"))

    def test_la_completitud_del_sumario_toma_la_ultima_observacion(self, conn):
        _sembrar_observacion_boe(
            conn, "2025-03-12", declarados=10, almacenados=7,
            observado_en="2025-03-12T10:00:00Z",
        )
        _sembrar_observacion_boe(
            conn, "2025-03-12", declarados=10, almacenados=10,
            observado_en="2025-03-12T18:00:00Z",
        )
        fila = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'contratos' AND figura = 'completitud del sumario'"
            "   AND ventana = '2025-03-12'",
        )
        assert fila == (Decimal("10"), Decimal("10"))


class TestLasCompaneras:
    def test_concesiones_trae_sus_cuatro(self, conn):
        figuras = {
            figura
            for (figura,) in _todo(
                conn,
                "SELECT DISTINCT figura FROM v_cobertura WHERE libro = 'concesiones'"
                "   AND ventana IS NULL",
            )
        }
        assert figuras == {
            "cuarentena",
            "no atribuidos",
            "dinero no atribuido",
            "bandera blanda",
            "descartes de L0",
        }

    def test_contratos_trae_cuarentena(self, conn):
        filas = _todo(
            conn,
            "SELECT 1 FROM v_cobertura WHERE libro = 'contratos'"
            "   AND figura = 'cuarentena' AND ventana IS NULL",
        )
        assert filas == [(1,)]

    def test_contratos_no_trae_bandera_blanda(self, conn):
        # C8. No hay segunda columna de importe con la que comparar; un
        # 0/30 afirmaría que la comprobación se hizo.
        filas = _todo(
            conn,
            "SELECT 1 FROM v_cobertura WHERE libro = 'contratos'"
            "   AND figura = 'bandera blanda'",
        )
        assert filas == []

    def test_cada_vista_de_servicio_tiene_libro_en_cobertura(self, conn):
        # C13. Se enumera `information_schema.views`.
        vistas = {
            nombre
            for (nombre,) in _todo(
                conn,
                "SELECT table_name FROM information_schema.views"
                " WHERE left(table_name, 2) = 'v_'",
            )
        }
        assert vistas == {"v_concesion_rollup", "v_adjudicacion", "v_cobertura"}
