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

import hashlib
import re
from datetime import date, timedelta
from decimal import Decimal

import pytest

from boe_agent.db import contratos as db_contratos
from boe_agent.db.convocantes import proyectar_convocantes
from boe_agent.db.organos import proyectar_organos
from boe_agent.db.paginas_redactadas import CoberturaIrreconciliable, cobertura
from boe_agent.fuentes.bdns import ENDPOINT_CONCESIONES
from boe_agent.parseo import anuncios
from boe_agent.parseo.anuncios import Contrato, ContratoEnCuarentena

pytestmark = pytest.mark.db

SOURCE_URL = "https://fixture/vistas"
PARSER_VERSION = "test-vistas"


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0014)."""
    return conexion_migrada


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


def _sembrar_contrato_cuarentena(conn, n: int, *, ventana: str = "2025-01-15") -> None:
    """Deja `n` filas de `contrato_cuarentena` ABIERTA, cada una anclada a
    su propio documento de L0 -- la FK `contrato_cuarentena_l0_documentos_fk`
    lo exige, y `endpoint = 'anuncio'` es el único valor que `0009` acepta
    para un `documento_id` `BOE-B-...`."""
    for i in range(n):
        documento_id = f"BOE-B-2025-{8_000 + i}"
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO l0_documentos (fuente, endpoint, ventana,"
                " documento_id, contenido, content_hash, source_url,"
                " parser_version) VALUES ('boe', 'anuncio', %s, %s,"
                " '<xml/>', %s, %s, %s) RETURNING fetched_at",
                (
                    ventana,
                    documento_id,
                    f"{8_000 + i:064x}",
                    SOURCE_URL,
                    PARSER_VERSION,
                ),
            )
            (fetched_at,) = cur.fetchone()
            cur.execute(
                "INSERT INTO contrato_cuarentena (fuente, endpoint, ventana,"
                " documento_id, fetched_at, invariante, detalle,"
                " parser_version) VALUES ('boe', 'anuncio', %s, %s, %s,"
                " 'xml_ilegible', 'no se pudo leer', %s)",
                (ventana, documento_id, fetched_at, PARSER_VERSION),
            )


def _sembrar_observacion_boe(
    conn,
    ventana: str,
    *,
    declarados: int | None = None,
    almacenados: int | None = None,
    desenlace: str | None = None,
    error: str | None = None,
    sumario_id: str | None = None,
    observado_en: str | None = None,
) -> None:
    """`observado_en` explícito porque `(ventana, observado_en)` es UNIQUE
    (`observaciones_boe_grano`) y dos llamadas seguidas con `now()` pueden
    caer en el mismo instante.

    `desenlace` se deduce de las cifras cuando no se nombra; los dos
    desenlaces que `0011` deja SIN `declarados` -- `'fallo'` y
    `'sin_edicion'` -- hay que pedirlos por su nombre, que es justamente
    la mitad de la población que la figura de completitud no puede servir."""
    if desenlace is None:
        desenlace = "completo" if almacenados == declarados else "incompleto"
    if desenlace == "fallo" and error is None:
        error = "SumarioIlegible"
    if desenlace == "sin_edicion":
        sumario_id = None
    elif sumario_id is None:
        sumario_id = f"BOE-S-{ventana[:4]}-1"
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO observaciones_boe (ventana, observado_en, desenlace,"
            " sumario_id, declarados, almacenados, error) VALUES"
            " (%s, coalesce(%s, now()), %s, %s, %s, %s, %s)",
            (
                ventana,
                observado_en,
                desenlace,
                sumario_id,
                declarados,
                almacenados,
                error,
            ),
        )


class TestElRollupNoPierdeNiMultiplicaFilas:
    def test_una_fila_vigente_es_una_fila_de_la_vista(self, conn):
        # `importe` y `ayuda_equivalente` distintos a propósito: la cifra que
        # la vista sirve es la segunda (DS8-6), y con las dos iguales servir
        # la facial bajo ese nombre pasaría en vacío.
        _sembrar_concesiones(
            conn, [{"importe": Decimal("1000.00"), "ayuda_equivalente": Decimal("100.00")}]
        )
        assert _uno(conn, "SELECT count(*) FROM v_concesion_rollup") == 1
        assert _uno(conn, "SELECT ayuda_equivalente FROM v_concesion_rollup") == Decimal(
            "100.00"
        )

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


class TestLaVistaDeAdjudicacionNoSirveLapidas:
    """El espejo de `test_una_lapida_no_sale` en el libro de contratos.
    Sin esta tanda, quitarle a `v_adjudicacion` su `WHERE k.valid_to IS
    NULL` se escapaba de la tanda entera -- medido: 45 de 45 en verde con
    el filtro borrado."""

    def test_una_lapida_no_sale(self, conn):
        _sembrar_contratos(conn, [{}])
        with conn.cursor() as cur:
            cur.execute("UPDATE contrato SET valid_to = now()")
        assert _uno(conn, "SELECT count(*) FROM v_adjudicacion") == 0

    def test_una_lapida_no_entra_en_las_dos_cifras_de_contratos(self, conn):
        # La lápida lleva NIF enmascarado y 1.000 €: si `v_adjudicacion`
        # la sirviera, las dos cifras que leen de ella se moverían las dos
        # -- el numerador de claves y los dos lados del dinero.
        _sembrar_contratos(
            conn,
            [
                {"nif_adjudicatario": "A08435356", "importe_adjudicacion": Decimal("500.00")},
                {"nif_adjudicatario": "****6603*", "importe_adjudicacion": Decimal("1000.00")},
            ],
        )
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE contrato SET valid_to = now()"
                " WHERE nif_adjudicatario = '****6603*'"
            )
        claves = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'contratos' AND figura = 'adjudicatario sin clave'"
            "   AND ventana IS NULL",
        )
        dinero = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'contratos' AND figura = 'dinero sin clave'"
            "   AND ventana IS NULL",
        )
        assert claves == (Decimal("0"), Decimal("1"))
        assert dinero == (Decimal("0"), Decimal("500.00"))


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

    def test_la_cuarentena_de_contratos_cuenta_anuncios_y_no_lotes(self, conn):
        # La población que esta fila nombra es "anuncios del BOE
        # intentados", y `contrato` es una fila por ADJUDICACIÓN
        # (`(documento_id, lote)`, índice `contrato_vigente_unico`)
        # mientras que `contrato_cuarentena` es una fila por ANUNCIO. Un
        # anuncio con tres lotes más un anuncio cuarentenado son DOS
        # anuncios intentados, no cuatro: con `count(*)` la cifra sale
        # 1/4 y el denominador mezcla dos granos. Sintético a propósito:
        # 27 de los 47 anuncios de la fixtura no declaran lote.
        _sembrar_contratos(
            conn,
            [
                {"documento_id": "BOE-B-2025-7001", "lote": "1"},
                {"documento_id": "BOE-B-2025-7001", "lote": "2"},
                {"documento_id": "BOE-B-2025-7001", "lote": "3"},
            ],
        )
        _sembrar_contrato_cuarentena(conn, 1)
        fila = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'contratos' AND figura = 'cuarentena'"
            "   AND ventana IS NULL",
        )
        assert fila == (Decimal("1"), Decimal("2"))

    def test_el_comprador_sin_dominio_no_cuenta_organos_retenidos_a_cero(self, conn):
        # S7 conserva la fila de un órgano que deja de llevar contratos
        # vigentes y le pone `contratos_vigentes = 0` (`db/organos.py`,
        # `_retener_a_cero`). Esa fila no es un "órgano vigente", así que
        # no puede engordar el denominador de esta cifra ni aportar al
        # numerador. Sintético: dos órganos, uno retenido a cero y sin
        # mapear, y el vigente sí mapeado.
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO organo (nif_organo, departamento_codigo,"
                " dominio_politica, contratos_vigentes,"
                " importe_adjudicacion_vigente, grafias)"
                " VALUES (%s, %s, %s, %s, 0, 1)",
                [
                    ("Q1111111A", "E05108", 3, 5),
                    ("Q2222222B", "ZZZZZ", 0, 0),
                ],
            )
        fila = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'contratos'"
            "   AND figura = 'comprador sin dominio mapeado'"
            "   AND ventana IS NULL",
        )
        assert fila == (Decimal("0"), Decimal("1"))

    def test_una_concesion_sin_convocante_tiene_su_propia_companera(self, conn):
        # Compañera de un NULO SERVIDO: `v_concesion_rollup.convocante_id`
        # sale NULL cuando la dimensión no está proyectada, y sin esta
        # fila nadie puede saber sobre cuántas filas pasa. Sintético:
        # `proyectar_convocantes` no se llama para la segunda.
        _sembrar_concesiones(conn, [{}, {}])
        proyectar_convocantes(conn)
        _sembrar_concesiones(conn, [{"id": 950_000, "cod_concesion": "V950000",
                                     "nivel3": "DIRECCION GENERAL HUERFANA",
                                     "content_hash": f"{950_000:064x}",
                                     "fila_hash": f"{950_000:064x}"}])
        fila = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'concesiones'"
            "   AND figura = 'sin convocante en la dimension'"
            "   AND ventana IS NULL",
        )
        assert fila == (Decimal("1"), Decimal("3"))

    def test_un_contrato_sin_comprador_tiene_su_propia_companera(self, conn):
        # `0020`: el contrato que no publica `nif_organo` no cuenta en
        # 'comprador sin fila en organo' (que exige NIF) ni en ninguna
        # `v_metrica_*` por comprador; ésta es su compañera.
        _sembrar_contratos(
            conn,
            [
                {"documento_id": "BOE-B-2025-7201", "nif_organo": "Q3333333C"},
                {"documento_id": "BOE-B-2025-7202", "nif_organo": None,
                 "departamento_codigo": None, "departamento_raw": None},
                {"documento_id": "BOE-B-2025-7203", "nif_organo": None,
                 "departamento_codigo": None, "departamento_raw": None},
            ],
        )
        fila = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'contratos'"
            "   AND figura = 'contrato sin comprador'"
            "   AND ventana IS NULL",
        )
        assert fila == (Decimal("2"), Decimal("3"))

    def test_un_comprador_sin_fila_en_organo_tiene_su_propia_companera(self, conn):
        # El otro NULO SERVIDO: `v_adjudicacion.dominio_politica` NULL con
        # `nif_organo` presente significa "comprador que la dimensión aún
        # no conoce", y es distinto de "contrato sin comprador". El
        # numerador cuenta sólo el primero.
        _sembrar_contratos(
            conn,
            [
                {"documento_id": "BOE-B-2025-7101", "nif_organo": "Q3333333C"},
                {"documento_id": "BOE-B-2025-7102", "nif_organo": None,
                 "departamento_codigo": None, "departamento_raw": None},
            ],
        )
        fila = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'contratos'"
            "   AND figura = 'comprador sin fila en organo'"
            "   AND ventana IS NULL",
        )
        assert fila == (Decimal("1"), Decimal("2"))

    def test_un_lote_sin_procedimiento_tiene_su_propia_companera(self, conn):
        # `0026` (S6b): la compañera de la fila NULA de
        # `v_metrica_procedimiento`. Por lotes, que es el grano de la fila;
        # desde `0029` (S9c) cuenta lotes y no filas, y su población se
        # llama "lotes vigentes" (aquí cada anuncio es un lote de una fila).
        _sembrar_contratos(
            conn,
            [
                {"documento_id": f"BOE-B-2025-{n}", "procedimiento_codigo": codigo,
                 "procedimiento_raw": texto}
                for n, codigo, texto in (
                    (7301, "1", "Abierto"), (7302, None, None),
                    (7303, None, None), (7304, None, None),
                )
            ],
        )
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE contrato SET valid_to = now()"
                " WHERE documento_id = 'BOE-B-2025-7304'"
            )
        fila = _fila(
            conn,
            "SELECT numerador, denominador, poblacion FROM v_cobertura"
            " WHERE libro = 'contratos'"
            "   AND figura = 'lote sin procedimiento'"
            "   AND ventana IS NULL",
        )
        assert fila == (Decimal("2"), Decimal("3"), "lotes vigentes")

    def test_una_poblacion_vacia_da_denominador_cero_y_no_una_fila_menos(self, conn):
        # Nada sembrado: `concesion`, `cuarentena`, `l0_paginas` vacías.
        fila = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = 'no atribuidos'"
            "   AND ventana IS NULL",
        )
        assert fila == (Decimal("0"), Decimal("0"))


def _sembrar_entidad(conn, nif: str, nombre: str, tipo_entidad: str) -> None:
    """Una fila de `entidad` con su grafía observada (la FK diferida
    `entidad_nombre_preferido_observado` de `0008` la exige al COMMIT).
    INSERT directo, no `proyectar_entidades`: aquí se mide la vista, y el
    tipo se nombra a mano para no depender de los dos CSV."""
    conn.execute(
        "INSERT INTO entidad (nif, nombre_preferido, nombre_preferido_fuente,"
        "                     tipo_entidad)"
        " VALUES (%s, %s, 'bdns', %s)",
        (nif, nombre, tipo_entidad),
    )
    conn.execute(
        "INSERT INTO entidad_nombre (entidad_clave, nombre_raw, fuente, veces)"
        " VALUES (%s, %s, 'bdns', 1)",
        ("nif:" + nif, nombre),
    )


class TestElTipoSinClasificarSeCuenta:
    """**P1-C7.** Las tres filas de `0016`, con las poblaciones del diseño
    §3.3. Todo sintético a propósito: dos entidades (una `sin_clasificar`,
    una `empresa`), una concesión vigente de cada una, una tercera cuyo NIF
    no tiene fila en `entidad`, y una lápida que no debe contar en nada.
    Los importes son distintos entre sí para que una suma equivocada no
    pueda coincidir por accidente."""

    @pytest.fixture
    def sembrada(self, conn):
        _sembrar_entidad(conn, "N0085425G", "ENTIDAD SIN TIPO", "sin_clasificar")
        _sembrar_entidad(conn, "B96863766", "EMPRESA CON TIPO", "empresa")
        _sembrar_concesiones(
            conn,
            [
                {"nif_beneficiario": "N0085425G", "importe": Decimal("10.00"), "ayuda_equivalente": Decimal("10.00")},
                {"nif_beneficiario": "B96863766", "importe": Decimal("200.00"), "ayuda_equivalente": Decimal("200.00")},
                # Sin fila en `entidad`: la dimensión aún no la ha visto.
                {"nif_beneficiario": "A08435356", "importe": Decimal("3000.00"), "ayuda_equivalente": Decimal("3000.00")},
                # La lápida: mismo NIF sin fila, y otra más del sin tipo;
                # ninguna de las dos debe entrar en ninguna cifra.
                {"nif_beneficiario": "A08435356", "importe": Decimal("40000.00"), "ayuda_equivalente": Decimal("40000.00")},
                {"nif_beneficiario": "N0085425G", "importe": Decimal("500000.00"), "ayuda_equivalente": Decimal("500000.00")},
            ],
        )
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE concesion SET valid_to = now() WHERE id IN (900003, 900004)"
            )
        conn.commit()
        return conn

    def _fila(self, conn, figura: str):
        filas = _todo(
            conn,
            "SELECT numerador, denominador, poblacion FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = %s AND ventana IS NULL",
            (figura,),
        )
        assert len(filas) == 1, filas
        return filas[0]

    def test_beneficiario_sin_tipo_cuenta_entidades_con_nif(self, sembrada):
        assert self._fila(sembrada, "beneficiario sin tipo de entidad") == (
            Decimal("1"),
            Decimal("2"),
            "entidades con NIF",
        )

    def test_una_entidad_sin_nif_no_entra_en_el_denominador(self, sembrada):
        # El nombre de la población es `entidades con NIF`: una entidad de
        # la procedencia `id_persona` no puede engordarlo.
        sembrada.execute(
            "INSERT INTO entidad (id_persona, nombre_preferido,"
            "                     nombre_preferido_fuente)"
            " VALUES (6276670, 'RYANAIR LTD', 'bdns')"
        )
        sembrada.execute(
            "INSERT INTO entidad_nombre (entidad_clave, nombre_raw, fuente, veces)"
            " VALUES ('idp:6276670', 'RYANAIR LTD', 'bdns', 1)"
        )
        numerador, denominador, _ = self._fila(
            sembrada, "beneficiario sin tipo de entidad"
        )
        assert (numerador, denominador) == (Decimal("1"), Decimal("2"))

    def test_el_dinero_huerfano_no_esta_en_ninguno_de_los_dos_lados(self, sembrada):
        numerador, denominador, poblacion = self._fila(
            sembrada, "dinero de beneficiario sin tipo"
        )
        assert (numerador, denominador) == (Decimal("10.00"), Decimal("210.00"))
        # Lo que daría un `LEFT JOIN` (el huérfano en el denominador) y lo
        # que daría olvidar la lápida -- ausentes, no sólo "otra cifra".
        assert denominador != Decimal("3210.00")
        assert numerador != Decimal("500010.00")
        assert poblacion == "euros de ayuda_equivalente vigentes con fila en entidad"

    def test_la_companera_cuenta_la_concesion_sin_fila_en_entidad(self, sembrada):
        assert self._fila(sembrada, "beneficiario sin fila en entidad") == (
            Decimal("1"),
            Decimal("3"),
            "concesiones vigentes con NIF",
        )

    def test_una_concesion_sin_nif_no_entra_en_la_companera(self, sembrada):
        # `concesiones vigentes con NIF`: la no atribuida ya tiene su fila
        # ('no atribuidos'); contarla aquí la metería como "sin fila en
        # entidad", que es otra pregunta.
        _sembrar_concesiones(
            sembrada,
            [{"id": 900_010, "cod_concesion": "V900010", "nif_beneficiario": None,
              "content_hash": f"{900_010:064x}", "fila_hash": f"{900_010:064x}"}],
        )
        numerador, denominador, _ = self._fila(
            sembrada, "beneficiario sin fila en entidad"
        )
        assert (numerador, denominador) == (Decimal("1"), Decimal("3"))


def _sembrar_ventana_barrida(
    conn, ventana: str, fetched_at: str, *, endpoint: str = ENDPOINT_CONCESIONES
) -> None:
    """Una página de L0 de BDNS con `fetched_at` nombrado: el horizonte de
    `v_retraso_publicacion` se mide contra la última recogida de cada
    ventana, así que aquí la fecha de recogida es el dato, no un `now()`.

    `endpoint` es el que escribe el barrido de verdad
    (`fuentes.bdns.ENDPOINT_CONCESIONES`): `v_ventanas_barridas` sólo cuenta
    ese, y una siembra con otro valor no sería un barrido."""
    conn.execute(
        "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size,"
        " total_elements, pagina, fetched_at, contenido, content_hash, registros,"
        " registros_descartados, source_url, parser_version) VALUES"
        " ('bdns', %s, %s, 100, 1, 0, %s, '{}', %s, 1, 0, %s, %s)",
        (endpoint, ventana, fetched_at,
         f"{abs(hash((endpoint, ventana, fetched_at))):064x}",
         SOURCE_URL, PARSER_VERSION),
    )


def _concesiones_con_retrasos(mes_y_retrasos, *, desde: int = 0) -> list[dict]:
    """Un `dict` por concesión, con `fecha_alta` puesta a `retraso` días de
    `fecha_concesion`: `[("2025-03-10", [5, 30])]` son dos concesiones del
    10 de marzo registradas a los 5 y a los 30 días."""
    filas: list[dict] = []
    for dia, retrasos in mes_y_retrasos:
        concedida = date.fromisoformat(dia)
        for retraso in retrasos:
            clave = 910_000 + desde + len(filas)
            filas.append(
                {
                    "id": clave,
                    "cod_concesion": f"V{clave}",
                    "fecha_concesion": concedida,
                    "fecha_alta": concedida + timedelta(days=retraso),
                    "content_hash": f"{clave:064x}",
                    "fila_hash": f"{clave:064x}",
                }
            )
    return filas


def _mes(conn, mes: str) -> dict:
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM v_retraso_publicacion WHERE mes = %s", (mes,))
        filas = cur.fetchall()
        nombres = [d.name for d in cur.description]
    assert len(filas) == 1, filas
    return dict(zip(nombres, filas[0]))


class TestElRetrasoSeSirvePorMesDeConcesion:
    """**P2-C2..C5** (`0017`). Todo sintético a propósito: las filas
    interesantes (un mes joven, un barrido parcial) no existen en la base
    de desarrollo, que sólo tiene enero de 2025 visto 19 meses tarde
    (diseño §7)."""

    def test_los_cuantiles_son_valores_observados(self, conn):
        # C2. Con `{1, 10}` `percentile_disc(0.5)` da 1 y `percentile_cont`
        # 5,5; con `{1, 2, 10}` los dos darían 2 y el test no mordería.
        _sembrar_concesiones(conn, _concesiones_con_retrasos([("2025-02-10", [1, 10])]))
        fila = _mes(conn, "2025-02")
        assert fila["retraso_p50"] == 1
        assert fila["retraso_p90"] == 10
        assert (fila["retraso_min"], fila["retraso_max"]) == (1, 10)
        assert fila["concesiones"] == 2

    def test_las_lapidas_no_entran_ni_en_la_cuenta_ni_en_los_cuantiles(self, conn):
        _sembrar_concesiones(
            conn,
            _concesiones_con_retrasos(
                [("2025-02-10", [1, 10, 500]), ("2025-05-10", [7])]
            ),
        )
        with conn.cursor() as cur:
            # La de 500 días y el único de mayo pasan a lápida.
            cur.execute(
                "UPDATE concesion SET valid_to = now() WHERE id IN (910002, 910003)"
            )
        fila = _mes(conn, "2025-02")
        assert fila["concesiones"] == 2
        assert (fila["retraso_max"], fila["retraso_p90"]) == (10, 10)
        assert _todo(
            conn, "SELECT mes FROM v_retraso_publicacion WHERE mes = '2025-05'"
        ) == []

    def test_el_horizonte_es_el_de_la_ventana_peor_recogida(self, conn):
        # C3. Dos ventanas de marzo: la del día 1, recogida por última vez
        # el 30 de abril (60 días); la del 31, recogida el 5 y el 20 de
        # abril (cuenta la última: 20 días). El horizonte del mes es 20;
        # `max` sobre ventanas daría 60 y `min` sobre recogidas daría 5.
        _sembrar_ventana_barrida(conn, "2025-03-01", "2025-04-30T12:00:00Z")
        _sembrar_ventana_barrida(conn, "2025-03-31", "2025-04-05T12:00:00Z")
        _sembrar_ventana_barrida(conn, "2025-03-31", "2025-04-20T12:00:00Z")
        _sembrar_concesiones(conn, _concesiones_con_retrasos([("2025-03-10", [5, 10])]))
        fila = _mes(conn, "2025-03")
        assert fila["horizonte_dias"] == 20
        assert (fila["ventanas_barridas"], fila["dias_del_mes"]) == (2, 31)
        # p90 = 10 < 20: un cuantil de verdad.
        assert fila["p90_censurado"] is False

    def test_un_p90_que_alcanza_el_horizonte_va_marcado(self, conn):
        _sembrar_ventana_barrida(conn, "2025-03-01", "2025-04-30T12:00:00Z")
        _sembrar_ventana_barrida(conn, "2025-03-31", "2025-04-20T12:00:00Z")
        _sembrar_concesiones(conn, _concesiones_con_retrasos([("2025-03-10", [5, 30])]))
        fila = _mes(conn, "2025-03")
        assert (fila["retraso_p90"], fila["horizonte_dias"]) == (30, 20)
        assert fila["p90_censurado"] is True

    def test_un_p90_igual_al_horizonte_tambien_va_marcado(self, conn):
        _sembrar_ventana_barrida(conn, "2025-03-31", "2025-04-20T12:00:00Z")
        _sembrar_concesiones(conn, _concesiones_con_retrasos([("2025-03-10", [5, 20])]))
        fila = _mes(conn, "2025-03")
        assert (fila["retraso_p90"], fila["horizonte_dias"]) == (20, 20)
        assert fila["p90_censurado"] is True

    def test_un_mes_sin_ventana_barrida_no_tiene_horizonte_ni_marca(self, conn):
        # C4. Sin ventana no se sabe: NULL, nunca `false`. `is None` y no
        # `== False` ni `not ...`, que dejarían pasar un `coalesce`.
        _sembrar_ventana_barrida(conn, "2025-03-31", "2025-04-20T12:00:00Z")
        _sembrar_concesiones(conn, _concesiones_con_retrasos([("2025-02-10", [1, 10])]))
        fila = _mes(conn, "2025-02")
        assert fila["horizonte_dias"] is None
        assert fila["p90_censurado"] is None
        assert (fila["ventanas_barridas"], fila["dias_del_mes"]) == (0, 28)
        assert _uno(
            conn,
            "SELECT count(*) FROM v_retraso_publicacion"
            " WHERE mes = '2025-02' AND horizonte_dias IS NULL"
            "   AND p90_censurado IS NULL",
        ) == 1

    def test_el_retraso_negativo_se_cuenta_sobre_las_vigentes(self, conn):
        # C5. Una negativa vigente, dos positivas vigentes, una negativa
        # lápida que no debe contar en ningún lado.
        _sembrar_concesiones(
            conn, _concesiones_con_retrasos([("2025-01-10", [-3, 4, 9, -8])])
        )
        with conn.cursor() as cur:
            cur.execute("UPDATE concesion SET valid_to = now() WHERE id = 910003")
        filas = _todo(
            conn,
            "SELECT numerador, denominador, poblacion FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = 'retraso negativo'"
            "   AND ventana IS NULL",
        )
        assert filas == [(Decimal("1"), Decimal("3"), "concesiones vigentes")]

    def test_las_ventanas_del_mes_van_al_grano_del_mes(self, conn):
        # C5. Enero con dos ventanas barridas (una recogida dos veces: sigue
        # siendo una ventana) sobre 31 días.
        _sembrar_ventana_barrida(conn, "2025-01-01", "2025-02-01T12:00:00Z")
        _sembrar_ventana_barrida(conn, "2025-01-01", "2025-02-02T12:00:00Z")
        _sembrar_ventana_barrida(conn, "2025-01-15", "2025-02-01T12:00:00Z")
        _sembrar_concesiones(conn, _concesiones_con_retrasos([("2025-01-10", [3])]))
        filas = _todo(
            conn,
            "SELECT ventana, numerador, denominador, poblacion FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = 'ventanas del mes barridas'",
        )
        assert filas == [
            ("2025-01", Decimal("2"), Decimal("31"), "dias del mes de concesion")
        ]


    def test_el_horizonte_no_depende_de_la_zona_de_la_sesion(self, conn):
        # Revisión de P2, 2026-09-23. La última recogida de la ventana del 31
        # de agosto es el 14 de septiembre a las 23:30 UTC, que en Madrid
        # (UTC+2 en septiembre) ya es día 15. El horizonte es una propiedad
        # de los datos: 14 días bajo las dos zonas. Un `::date` desnudo
        # sobre el `timestamptz` diría 15 en Madrid.
        _sembrar_ventana_barrida(conn, "2026-08-31", "2026-09-14 23:30:00+00")
        _sembrar_concesiones(conn, _concesiones_con_retrasos([("2026-08-10", [3])]))
        horizontes = {}
        try:
            for zona in ("Europe/Madrid", "UTC"):
                conn.execute(f"SET TimeZone = '{zona}'")
                horizontes[zona] = _mes(conn, "2026-08")["horizonte_dias"]
        finally:
            conn.execute("RESET TimeZone")
        assert horizontes == {"Europe/Madrid": 14, "UTC": 14}

    def test_una_ventana_de_otro_endpoint_no_es_un_barrido(self, conn):
        # Revisión de P2. `l0_paginas` guarda cualquier endpoint de BDNS; una
        # página de `grandesbeneficiarios/busqueda` con una `ventana` de
        # marzo no dice nada de las concesiones de marzo. Recogida a los 5
        # días, antes que la de verdad (20): si contara, el horizonte
        # bajaría a 5 y las ventanas subirían a 2.
        _sembrar_ventana_barrida(
            conn, "2025-03-26", "2025-03-31T12:00:00Z",
            endpoint="grandesbeneficiarios/busqueda",
        )
        _sembrar_ventana_barrida(conn, "2025-03-31", "2025-04-20T12:00:00Z")
        _sembrar_concesiones(conn, _concesiones_con_retrasos([("2025-03-10", [5])]))
        fila = _mes(conn, "2025-03")
        assert (fila["ventanas_barridas"], fila["horizonte_dias"]) == (1, 20)
        assert _todo(
            conn,
            "SELECT mes, ventanas_barridas FROM v_ventanas_barridas",
        ) == [("2025-03", 1)]

    def test_una_ventana_de_un_dia_que_no_ha_llegado_no_es_un_barrido(self, conn):
        # Revisión de P2. Una ventana de 2035 recogida hoy (`fetched_at` por
        # defecto, `now()`) tiene su última recogida ANTES que su día: no es
        # un barrido de nada, y contarla daría un horizonte negativo.
        conn.execute(
            "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size,"
            " total_elements, pagina, contenido, content_hash, registros,"
            " registros_descartados, source_url, parser_version) VALUES"
            " ('bdns', %s, '2035-01-15', 100, 1, 0, '{}', %s, 1, 0, %s, %s)",
            (ENDPOINT_CONCESIONES, f"{2035:064x}", SOURCE_URL, PARSER_VERSION),
        )
        _sembrar_concesiones(conn, _concesiones_con_retrasos([("2035-01-10", [3])]))
        fila = _mes(conn, "2035-01")
        assert fila["horizonte_dias"] is None
        assert fila["ventanas_barridas"] == 0
        assert fila["p90_censurado"] is None

    def test_un_mes_barrido_sin_concesiones_sale_en_cobertura(self, conn):
        # Revisión de P2. La fila de `v_cobertura` lee `v_ventanas_barridas`,
        # no `v_retraso_publicacion`: un mes barrido que no trajo ninguna
        # concesión sale con su par, y no desaparece por no formar grupo en
        # `concesion`. Mayo tiene 31 días; ninguna concesión sembrada.
        _sembrar_ventana_barrida(conn, "2025-05-01", "2025-06-01T12:00:00Z")
        _sembrar_ventana_barrida(conn, "2025-05-02", "2025-06-01T12:00:00Z")
        filas = _todo(
            conn,
            "SELECT ventana, numerador, denominador, poblacion FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = 'ventanas del mes barridas'",
        )
        assert filas == [
            ("2025-05", Decimal("2"), Decimal("31"), "dias del mes de concesion")
        ]
        assert _todo(
            conn, "SELECT mes FROM v_retraso_publicacion WHERE mes = '2025-05'"
        ) == []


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

    def test_la_vista_no_convierte_la_ventana_en_fecha(self, conn):
        # C10. Este test sembraba '2025-01-01/2025-01-31' en `l0_paginas` y
        # comprobaba que la vista lo servía igual. Desde `0015` esa fila ya
        # no se puede escribir (`l0_paginas_ventana_es_fecha_iso`; el rechazo
        # lo prueba `test_paginas_redactadas_esquema.py`), así que se afirma
        # lo que C10 protegía: que la vista trata `ventana` como texto y no
        # la convierte a fecha, que es lo que la haría caer ante un valor
        # que no lo sea.
        definicion = _fila(conn, "SELECT pg_get_viewdef('v_cobertura'::regclass)")[0]
        # Desde `0036` (A8b) la vista convierte a fecha dos literales, los
        # topes del periodo cuando no hay ajuste ('-infinity' e 'infinity'), y
        # compara cada `ventana` como texto (`0036` (d)). Lo que se vigila es
        # que no convierta nada más.
        convertidos = set(re.findall(r"('[^']*'|[\w.]+\)?)::date\b", definicion))
        assert convertidos <= {"'-infinity'", "'infinity'"}, convertidos
        # Desde `0017`, `v_cobertura` lee `v_ventanas_barridas`, que SÍ
        # convierte `ventana::date` -- una conversión anidada que
        # `pg_get_viewdef` de arriba no ve. Es segura porque `l0_paginas`
        # lleva `l0_paginas_ventana_es_fecha_iso` (`0015`): ninguna fila
        # con forma de rango puede estar ahí. La CHECK es de FORMA
        # (`AAAA-MM-DD`), no de calendario -- un `2025-02-30` la pasaría y
        # haría caer el `::date`; el único escritor pasa `dia.isoformat()`.
        # Se nombra aquí para que la garantía de la que cuelga la conversión
        # anidada esté vigilada: si alguien la retira, esto se pone rojo.
        assert _todo(
            conn,
            "SELECT conname FROM pg_constraint"
            " WHERE conrelid = 'l0_paginas'::regclass"
            "   AND conname = 'l0_paginas_ventana_es_fecha_iso'",
        ) == [("l0_paginas_ventana_es_fecha_iso",)]

    def test_la_completitud_del_sumario_toma_la_ultima_observacion(self, conn):
        # La última observación es la INCOMPLETA, y sus dos cifras son
        # distintas entre sí a propósito: con `(10, 10)` -- la forma que
        # este test tenía -- intercambiar numerador y denominador en la
        # vista no movía nada. 'incompleto' no se observó en enero de
        # 2025 (`0011`): las dos observaciones son sintéticas.
        _sembrar_observacion_boe(
            conn, "2025-03-12", declarados=10, almacenados=10,
            observado_en="2025-03-12T10:00:00Z",
        )
        _sembrar_observacion_boe(
            conn, "2025-03-12", declarados=10, almacenados=7,
            observado_en="2025-03-12T18:00:00Z",
        )
        fila = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'contratos' AND figura = 'completitud del sumario'"
            "   AND ventana = '2025-03-12'",
        )
        assert fila == (Decimal("7"), Decimal("10"))


class TestUnDiaAOscurasSeVeYSeCuenta:
    """`0011` deja `declarados` a NULL en los dos desenlaces que no traen
    declaración (`'fallo'` y `'sin_edicion'`), así que la figura de
    completitud no puede servirlos sin romper `numerador <= denominador`.
    Lo que no puede pasar es que desaparezcan: un día cuya última
    observación es un fallo se cuenta en su propia figura."""

    def test_una_ventana_solo_con_fallo_no_sale_en_completitud(self, conn):
        _sembrar_observacion_boe(
            conn, "2025-03-13", desenlace="fallo",
            observado_en="2025-03-13T10:00:00Z",
        )
        filas = _todo(
            conn,
            "SELECT 1 FROM v_cobertura WHERE libro = 'contratos'"
            "   AND figura = 'completitud del sumario'"
            "   AND ventana = '2025-03-13'",
        )
        assert filas == []

    def test_una_ventana_solo_con_fallo_se_cuenta_en_su_figura(self, conn):
        _sembrar_observacion_boe(
            conn, "2025-03-13", desenlace="fallo",
            observado_en="2025-03-13T10:00:00Z",
        )
        _sembrar_observacion_boe(
            conn, "2025-03-14", declarados=5, almacenados=5,
            observado_en="2025-03-14T10:00:00Z",
        )
        fila = _fila(
            conn,
            "SELECT numerador, denominador, poblacion FROM v_cobertura"
            " WHERE libro = 'contratos'"
            "   AND figura = 'ventanas cuya última observación es fallo'"
            "   AND ventana IS NULL",
        )
        assert fila == (Decimal("1"), Decimal("2"), "ventanas del BOE observadas")

    def test_un_exito_viejo_no_tapa_un_fallo_nuevo(self, conn):
        # El defecto que esta tanda cierra: con `WHERE declarados IS NOT
        # NULL` DENTRO del `DISTINCT ON`, el 3/5 de las diez de la mañana
        # seguía sirviéndose como si fuera el estado del día, y el fallo
        # de las seis de la tarde no aparecía en ninguna fila de la vista.
        _sembrar_observacion_boe(
            conn, "2025-03-13", declarados=5, almacenados=3,
            observado_en="2025-03-13T10:00:00Z",
        )
        _sembrar_observacion_boe(
            conn, "2025-03-13", desenlace="fallo",
            observado_en="2025-03-13T18:00:00Z",
        )
        completitud = _todo(
            conn,
            "SELECT 1 FROM v_cobertura WHERE libro = 'contratos'"
            "   AND figura = 'completitud del sumario'"
            "   AND ventana = '2025-03-13'",
        )
        fallos = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'contratos'"
            "   AND figura = 'ventanas cuya última observación es fallo'"
            "   AND ventana IS NULL",
        )
        assert completitud == []
        assert fallos == (Decimal("1"), Decimal("1"))

    def test_un_dia_sin_edicion_tampoco_sale_en_completitud(self, conn):
        # 4 de los 31 días de enero de 2025 (`0011`): un domingo no
        # declara nada, así que tampoco tiene denominador -- y no es un
        # fallo, así que no engorda el numerador de la figura de arriba.
        _sembrar_observacion_boe(
            conn, "2025-01-05", desenlace="sin_edicion",
            observado_en="2025-01-05T10:00:00Z",
        )
        completitud = _todo(
            conn,
            "SELECT 1 FROM v_cobertura WHERE libro = 'contratos'"
            "   AND figura = 'completitud del sumario'"
            "   AND ventana = '2025-01-05'",
        )
        fallos = _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = 'contratos'"
            "   AND figura = 'ventanas cuya última observación es fallo'"
            "   AND ventana IS NULL",
        )
        assert completitud == []
        assert fallos == (Decimal("0"), Decimal("1"))


def _encolar(conn, fuente: str, estados: list[str]) -> None:
    """Una fila de `cola_de_trabajo` por estado, en días consecutivos de
    enero de 2025. INSERT crudo, sin `db/cola.py`: lo que se mide aquí es la
    vista. Sintético a propósito -- la cola de 5433 está vacía (DO1-5)."""
    with conn.cursor() as cur:
        for dia, estado in enumerate(estados, start=1):
            cur.execute(
                "INSERT INTO cola_de_trabajo"
                " (fuente, ventana, estado, intentos, ultimo_error, reclamada_en)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                (
                    fuente,
                    f"2025-01-{dia:02d}",
                    estado,
                    5 if estado == "dead_letter" else 0,
                    "TransportError" if estado == "dead_letter" else None,
                    "2026-09-23T10:00:00Z" if estado == "en_curso" else None,
                ),
            )


def _dead_letter(conn, libro: str):
    return _todo(
        conn,
        "SELECT numerador, denominador, poblacion FROM v_cobertura"
        " WHERE libro = %s AND figura = 'dias en dead_letter'",
        (libro,),
    )


class TestUnDiaMuertoSeCuentaYNoSeBorra:
    """`0021` (unidad O1, O1-C3 y DO1-6): los días que agotaron sus intentos
    son una compañera de su libro en `v_cobertura`, no un informe aparte.
    Numerador: filas en `dead_letter`; denominador: TODAS las filas de esa
    fuente, sea cual sea su estado."""

    def test_el_denominador_son_todos_los_estados(self, conn):
        # Dos `fallido` y un `dead_letter`: contar el estado equivocado da
        # 2/6, no 1/6.
        _encolar(
            conn, "bdns",
            ["pendiente", "en_curso", "hecho", "fallido", "fallido", "dead_letter"],
        )
        assert _dead_letter(conn, "concesiones") == [
            (Decimal("1"), Decimal("6"), "dias encolados de BDNS")
        ]

    def test_la_cola_vacia_da_cero_de_cero_y_no_una_fila_menos(self, conn):
        assert _dead_letter(conn, "concesiones") == [
            (Decimal("0"), Decimal("0"), "dias encolados de BDNS")
        ]
        assert _dead_letter(conn, "contratos") == [
            (Decimal("0"), Decimal("0"), "dias encolados del BOE")
        ]

    def test_cada_libro_cuenta_solo_su_fuente(self, conn):
        # Los dos libros nunca se suman: un día muerto de BDNS no es del BOE.
        _encolar(conn, "bdns", ["dead_letter", "hecho", "hecho"])
        _encolar(conn, "boe", ["dead_letter", "dead_letter", "fallido", "hecho"])
        assert _dead_letter(conn, "concesiones") == [
            (Decimal("1"), Decimal("3"), "dias encolados de BDNS")
        ]
        assert _dead_letter(conn, "contratos") == [
            (Decimal("2"), Decimal("4"), "dias encolados del BOE")
        ]

    def test_va_sin_ventana(self, conn):
        _encolar(conn, "boe", ["dead_letter"])
        filas = _todo(
            conn,
            "SELECT libro, ventana FROM v_cobertura"
            " WHERE figura = 'dias en dead_letter' ORDER BY libro",
        )
        assert filas == [("concesiones", None), ("contratos", None)]


class TestLasCompaneras:
    def test_concesiones_trae_todas_sus_companeras(self, conn):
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
            # `0032` (B3): su compañera, la de los registros en cuarentena que
            # siguen con una versión vigente en `concesion`.
            "cuarentena con concesion vigente",
            # `0032` (B4): las ventanas de L0 que L1 no refleja.
            "ventanas de L0 sin reflejo en L1",
            "no atribuidos",
            "dinero no atribuido",
            "bandera blanda",
            "descartes de L0",
            "sin convocante en la dimension",
            # `0016` (unidad P1, P1-C7): el tipo desconocido, su dinero y
            # la compañera del JOIN que el dinero hace.
            "beneficiario sin tipo de entidad",
            "dinero de beneficiario sin tipo",
            "beneficiario sin fila en entidad",
            # `0017` (unidad P2, P2-C5). Sólo una: su hermana `ventanas del
            # mes barridas` va al grano del mes y no sale con `ventana IS
            # NULL` -- la vigila `TestElRetrasoSeSirvePorMesDeConcesion`.
            "retraso negativo",
            # `0022` (D6-3): lo que la fuente retiró después de publicarlo.
            "registros retirados",
            "dinero retirado",
            # `0021` (unidad O1, O1-C3): los días de BDNS que agotaron sus
            # intentos. La vigila `TestUnDiaMuertoSeCuentaYNoSeBorra`.
            "dias en dead_letter",
            # `0027` (unidad P5b, DP5b-4): las convocatorias con concesiones
            # vigentes sin ruta de la versión servida, y su dinero; lo que
            # `v_metrica_ruta` deja fuera.
            "convocatoria sin ruta clasificada",
            "dinero de convocatoria sin ruta",
        }

    def test_contratos_trae_cuarentena(self, conn):
        filas = _todo(
            conn,
            "SELECT 1 FROM v_cobertura WHERE libro = 'contratos'"
            "   AND figura = 'cuarentena' AND ventana IS NULL",
        )
        assert filas == [(1,)]

    def test_contratos_trae_las_formalizaciones_de_l0_que_l1_no_sostiene(self, conn):
        # `0032` (B4): la fila que dice si L1 sostiene lo que L0 adjudica.
        filas = _todo(
            conn,
            "SELECT 1 FROM v_cobertura WHERE libro = 'contratos'"
            "   AND figura = 'formalizaciones de L0 sin contrato ni cuarentena'"
            "   AND ventana IS NULL",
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
        # C13. Se enumera `information_schema.views`, donde una vista
        # materializada no sale: esta enumeración sostiene también C11
        # (ninguna vista de servicio es materializada).
        vistas = {
            nombre
            for (nombre,) in _todo(
                conn,
                "SELECT table_name FROM information_schema.views"
                " WHERE left(table_name, 2) = 'v_'",
            )
        }
        assert vistas == {
            "v_concesion_rollup",
            "v_adjudicacion",
            "v_cobertura",
            # `0017`: su libro en `v_cobertura` es `ventanas del mes
            # barridas`, y su negativo, `retraso negativo`.
            "v_retraso_publicacion",
            # Revisión de P2: el agregado de ventanas partido en su propia
            # vista; su libro es el mismo `ventanas del mes barridas`, que
            # ahora la lee a ella.
            "v_ventanas_barridas",
            # `0019` (P7): las siete métricas. Su libro es su primera
            # columna, y `tests/db/test_metricas_esquema.py` exige que cada
            # libro servido tenga filas en `v_cobertura`.
            "v_metrica_concentracion_convocante",
            "v_metrica_dependencia_beneficiario",
            "v_metrica_pares_repetidos",
            "v_metrica_composicion",
            "v_metrica_fin_de_mes",
            "v_metrica_concentracion_organo",
            "v_metrica_solapamiento",
            # `0026` (S6b): la mezcla de procedimientos. Su libro es
            # `contratos`, y su NULO tiene compañera: 'lote sin procedimiento'.
            "v_metrica_procedimiento",
            # `0027` (P5b): la ruta por convocatoria y su horquilla. Su libro
            # es `concesiones`; lo que no tiene ruta lo cuentan
            # `convocatoria sin ruta clasificada` y su dinero.
            "v_ruta_convocatoria",
            "v_metrica_ruta",
            # `0033` (A8): las dos piezas del periodo de las métricas. No
            # sirven ninguna cifra ni llevan `libro`: `v_periodo` es una fila
            # con los dos ajustes locales, y `v_anuncio_publicado` el día del
            # BOE de cada anuncio de L0. Lo que sirven son las métricas que
            # las leen, con sus compañeras de siempre.
            "v_periodo",
            "v_anuncio_publicado",
            # `0035` (A5): el top-3, la dependencia y los pares de contratos.
            # Su libro es `contratos`; lo que dejan fuera (los adjudicatarios
            # sin clave, el `euros_top3` nulo de un órgano sin ninguno) ya lo
            # cuentan `adjudicatario sin clave` y `dinero sin clave` (DA5-2).
            "v_metrica_concentracion_organo_top3",
            "v_metrica_dependencia_adjudicatario",
            "v_metrica_pares_organo_adjudicatario",
            # `0038` (A6): el retraso por convocante. Su libro es
            # `concesiones`; lo que deja fuera (una concesión sin convocante)
            # lo cuenta `sin convocante en la dimension`, y su horizonte es
            # el de `ventanas del mes barridas` (DA6-1).
            "v_retraso_convocante",
            # `0039` (A2b+A3b): el CPV y la marca PYME, para las páginas. Las
            # dos métricas son del libro `contratos`; lo que dejan sin decir
            # (un lote sin CPV legible, una adjudicación sin marca) lo cuentan
            # las dos filas de `v_cobertura_paginas`, que va fuera de
            # `v_cobertura` para no mover la huella del chat (DAb-2). Las dos
            # de ayuda sólo dan una unión a quien las lee.
            "v_cpv_anuncio",
            "v_adjudicacion_pyme",
            "v_cobertura_paginas",
            "v_metrica_cpv",
            "v_metrica_pyme",
            # `0045` (ALM-1): el recorte de L0 de cada ventana, la regla de
            # `0043` en una sola vista. No sirve ninguna cifra ni lleva `libro`:
            # lo leen `v_cobertura` y `v_ventanas_barridas`, que ya tienen el
            # suyo.
            "v_recorte_l0",
            # `0046` (ALM-3): cada concesión vigente con la clave de su
            # receptor, la de `entidad`. No sirve ninguna cifra ni lleva
            # `libro`: la leen las métricas de concesiones, que ya tienen el
            # suyo.
            "v_concesion_clave",
        }, (
            "una vista de servicio que no esté en este conjunto no está "
            "prohibida: le falta su libro en `v_cobertura`. C13 ata las dos "
            "cosas -- añadir una cuarta vista es añadirle aquí su nombre Y "
            "darle en `v_cobertura` las compañeras que sus nulos servidos "
            "necesiten, no quitarla"
        )


# --------------------------------------------- lo retirado (0022, D6-3)


class TestLoRetiradoSeCuentaYNoDesaparece:
    """Una lápida sin versión vigente detrás es un registro retirado; su
    dinero es el de su última versión. Un código que volvió a tener versión
    vigente no está retirado. Con la tabla vacía, 0/0 y no una ausencia."""

    def _par(self, conn, libro, figura):
        return _fila(
            conn,
            "SELECT numerador, denominador FROM v_cobertura"
            " WHERE libro = %s AND figura = %s AND ventana IS NULL",
            (libro, figura),
        )

    def test_una_lapida_sin_vigente_cuenta_como_retirada_con_su_dinero(self, conn):
        _sembrar_concesiones(
            conn,
            [
                {"valid_from": "2026-09-14", "valid_to": None},
                {"valid_from": "2026-09-14", "valid_to": None},
                {"cod_concesion": "V777", "importe": Decimal("300.00"),
                 "ayuda_equivalente": Decimal("300.00"),
                 "valid_from": "2026-09-14", "valid_to": "2026-09-23"},
            ],
        )
        assert self._par(conn, "concesiones", "registros retirados") == (Decimal("1"), Decimal("3"))
        assert self._par(conn, "concesiones", "dinero retirado") == (Decimal("300.00"), Decimal("500.00"))

    def test_una_lapida_seguida_de_una_version_vigente_no_es_una_retirada(self, conn):
        # La concesión re-fechada del 2026-09-23 (`SB89121518`): vuelve
        # `reabierta` y con otro importe; cuenta el dinero de la última.
        _sembrar_concesiones(
            conn,
            [
                {"cod_concesion": "V777", "importe": Decimal("300.00"),
                 "ayuda_equivalente": Decimal("300.00"),
                 "valid_from": "2026-09-14", "valid_to": "2026-09-23"},
                {"cod_concesion": "V777", "importe": Decimal("140.00"),
                 "ayuda_equivalente": Decimal("140.00"),
                 "valid_from": "2026-09-24", "valid_to": None},
            ],
        )
        assert self._par(conn, "concesiones", "registros retirados") == (Decimal("0"), Decimal("1"))
        assert self._par(conn, "concesiones", "dinero retirado") == (Decimal("0"), Decimal("140.00"))

    def test_contratos_por_documento_y_lote(self, conn):
        _sembrar_contratos(
            conn,
            [
                {"documento_id": "BOE-B-2025-1", "lote": "1",
                 "valid_from": "2026-09-14", "valid_to": None},
                {"documento_id": "BOE-B-2025-1", "lote": "2",
                 "importe_adjudicacion": Decimal("250.00"),
                 "valid_from": "2026-09-14", "valid_to": "2026-09-23"},
                {"documento_id": "BOE-B-2025-2", "valid_from": "2026-09-14", "valid_to": None},
            ],
        )
        assert self._par(conn, "contratos", "registros retirados") == (Decimal("1"), Decimal("3"))
        assert self._par(conn, "contratos", "dinero retirado") == (Decimal("250.00"), Decimal("2250.00"))

    def test_con_las_tablas_vacias_sale_cero_de_cero_y_no_una_ausencia(self, conn):
        for libro in ("concesiones", "contratos"):
            assert self._par(conn, libro, "registros retirados") == (Decimal("0"), Decimal("0"))
            assert self._par(conn, libro, "dinero retirado") == (Decimal("0"), Decimal("0"))


# ------------------------------- cada página cuenta una vez (0023, S8b)


def _sembrar_recogida(
    conn,
    ventana: str,
    *,
    fetched_at: str,
    registros: int,
    descartados: int,
    total_elements: int,
    pagina: int = 0,
    page_size: int = 100,
    endpoint: str = ENDPOINT_CONCESIONES,
) -> None:
    """Una recogida de una página de L0 con `fetched_at` NOMBRADO.

    `_sembrar_l0_paginas` deja `fetched_at` en `now()`, que dentro de una
    transacción es constante: dos recogidas de la misma página chocarían
    contra `l0_paginas_grano` (`fuente, endpoint, ventana, page_size,
    pagina, fetched_at`). Aquí la hora de la recogida es el dato -- qué
    recogida es la última --, así que se escribe siempre.

    `endpoint` por defecto es el que escribe el barrido de verdad
    (`fuentes.bdns.ENDPOINT_CONCESIONES`), el que
    `paginas_redactadas.cobertura()` lee por defecto. `content_hash` es un
    sha256 sintético de las coordenadas de la fila: lo que se prueba no
    depende de él, sólo tiene que pasar `l0_paginas_hash_es_sha256_hex`."""
    huella = hashlib.sha256(
        repr((endpoint, ventana, page_size, pagina, fetched_at)).encode()
    ).hexdigest()
    conn.execute(
        "INSERT INTO l0_paginas (fuente, endpoint, ventana, page_size,"
        " total_elements, pagina, fetched_at, contenido, content_hash, registros,"
        " registros_descartados, source_url, parser_version) VALUES"
        " ('bdns', %s, %s, %s, %s, %s, %s, '{}', %s, %s, %s, %s, %s)",
        (endpoint, ventana, page_size, total_elements, pagina, fetched_at,
         huella, registros, descartados, SOURCE_URL, PARSER_VERSION),
    )


def _descartes_de_l0(conn) -> dict:
    """Las filas `descartes de L0` de `v_cobertura`, `ventana -> (numerador,
    denominador)`; la fila de toda la población va bajo `None`."""
    return {
        ventana: (numerador, denominador)
        for ventana, numerador, denominador in _todo(
            conn,
            "SELECT ventana, numerador, denominador FROM v_cobertura"
            " WHERE libro = 'concesiones' AND figura = 'descartes de L0'",
        )
    }


class TestCadaPaginaCuentaUnaVez:
    """**S8b-C1..C5 y C7 con una página re-pedida** (`0023`, diseño
    `2026-09-23-unidad-s8b-descartes-design.md` §4).

    `l0_paginas` es append-only: una página pedida otra vez se guarda otra
    vez. `descartes de L0` cuenta la última recogida de cada página del
    recorte vigente de su ventana -- la regla de
    `paginas_redactadas._recorte_vigente` --, no cada recogida.

    Todas las cifras son sintéticas a propósito, elegidas para que cada
    mutación del diseño dé un par distinto del esperado. La forma sí es la
    medida en 5433 el 2026-09-23 (diseño §1): una página guardada dos veces,
    y un día `repaginada` que reescribe su recorte entero con otro
    `total_elements`. Un mismo día a dos `page_size`, y una misma página
    bajo dos `endpoint`, no se han medido nunca: 34 ventanas, 34 recortes y
    un solo `endpoint` hoy.

    Las dos copias de la regla se miran juntas: C1 y C2 leen también
    `cobertura()`, como C4 y el desempate del paso 1 más abajo. El `id DESC`
    del paso 2 (la última recogida de cada página) no lo puede ver ningún
    test, en ninguna de las dos copias: `l0_paginas_grano` no deja guardar
    dos recogidas de la misma página del mismo recorte a la misma hora, así
    que el `fetched_at` nunca empata ahí."""

    def test_una_pagina_guardada_dos_veces_cuenta_una(self, conn):
        # S8b-C1. La página 0 de 2025-02-03 se recogió dos veces (90 + 10 y
        # luego 95 + 11); 2025-02-04 una sola. Sumando cada recogida, la fila
        # de la ventana leería 21 / 206 y la total 23 / 248.
        _sembrar_recogida(conn, "2025-02-03", fetched_at="2026-09-14T10:00:00Z",
                          page_size=200,
                          registros=90, descartados=10, total_elements=100)
        _sembrar_recogida(conn, "2025-02-03", fetched_at="2026-09-23T11:00:00Z",
                          page_size=200,
                          registros=95, descartados=11, total_elements=106)
        _sembrar_recogida(conn, "2025-02-04", fetched_at="2026-09-14T10:00:00Z",
                          registros=40, descartados=2, total_elements=42)
        filas = _descartes_de_l0(conn)
        assert filas["2025-02-03"] == (Decimal("11"), Decimal("106"))
        assert filas["2025-02-04"] == (Decimal("2"), Decimal("42"))
        assert filas[None] == (Decimal("13"), Decimal("148"))
        assert len(filas) == 3
        # La otra copia de la regla, el paso 2 de `_recorte_vigente` (spec,
        # «The current cut»), sobre la misma recogida doble: la vieja también
        # cuadra (90 + 10 = 100).
        python = cobertura(conn, ventana="2025-02-03")
        assert (python["descartados"], python["recibidos"]) == (11, 106)

    def test_la_recogida_que_cuenta_es_la_ultima_y_no_la_ultima_insertada(self, conn):
        # S8b-C2. La recogida más reciente se INSERTA primero (su `id` es el
        # menor), así que un orden por `id` solo, o por `fetched_at ASC`,
        # serviría la vieja (90 + 10) y no la última (95 + 11).
        _sembrar_recogida(conn, "2025-02-03", fetched_at="2026-09-23T11:00:00Z",
                          page_size=200,
                          registros=95, descartados=11, total_elements=106)
        _sembrar_recogida(conn, "2025-02-03", fetched_at="2026-09-14T10:00:00Z",
                          page_size=200,
                          registros=90, descartados=10, total_elements=100)
        filas = _descartes_de_l0(conn)
        assert filas["2025-02-03"] == (Decimal("11"), Decimal("106"))
        assert filas[None] == (Decimal("11"), Decimal("106"))
        # En Python: con el paso 2 de `_recorte_vigente` (spec, «The current
        # cut») ordenado por `id` solo, sólo esta aserción se pone roja (medido
        # el 2026-10-14).
        python = cobertura(conn, ventana="2025-02-03")
        assert (python["descartados"], python["recibidos"]) == (11, 106)

    def test_solo_cuenta_el_recorte_vigente(self, conn):
        # S8b-C3. 2025-02-05 se pidió a `page_size` 100 (páginas 0 y 1) y
        # después a 200 (página 0 sola): dos particiones de la misma
        # población, no dos versiones. Sirve sólo el recorte de 200. Sin el
        # recorte, la página 1 del de 100 se colaría (17 / 202), y sumando
        # todo saldría 27 / 402.
        _sembrar_recogida(conn, "2025-02-05", fetched_at="2026-09-14T10:00:00Z",
                          pagina=0, page_size=100,
                          registros=90, descartados=10, total_elements=150)
        _sembrar_recogida(conn, "2025-02-05", fetched_at="2026-09-14T10:00:05Z",
                          pagina=1, page_size=100,
                          registros=45, descartados=5, total_elements=150)
        _sembrar_recogida(conn, "2025-02-05", fetched_at="2026-09-23T11:00:00Z",
                          pagina=0, page_size=200,
                          registros=140, descartados=12, total_elements=152)
        filas = _descartes_de_l0(conn)
        assert filas["2025-02-05"] == (Decimal("12"), Decimal("152"))
        assert filas[None] == (Decimal("12"), Decimal("152"))

    def test_cada_ventana_es_la_cobertura_de_paginas_redactadas(self, conn):
        # S8b-C4, una definición. Cuatro ventanas, cada una cuadrada contra
        # su `total_elements` para que `cobertura()` no lance:
        # - 2025-03-03, `repaginada`: el recorte entero reescrito con otro
        #   total (150 -> 151), como los seis días de enero el 2026-09-23;
        # - 2025-03-04, la misma página guardada dos veces con las mismas
        #   cifras, como la de la fixture 2026-09-04 (19 s de diferencia);
        # - 2025-03-05, re-cortada de `page_size` 100 a 200;
        # - 2025-03-06, una sola recogida.
        for fetched_at, paginas, total in (
            ("2026-09-14T10:00:00Z", ((95, 5), (48, 2)), 150),
            ("2026-09-23T11:00:00Z", ((94, 6), (49, 2)), 151),
        ):
            for pagina, (registros, descartados) in enumerate(paginas):
                _sembrar_recogida(conn, "2025-03-03", fetched_at=fetched_at,
                                  pagina=pagina, registros=registros,
                                  descartados=descartados, total_elements=total)
        for fetched_at in ("2026-09-12T09:09:18Z", "2026-09-12T09:09:37Z"):
            _sembrar_recogida(conn, "2025-03-04", fetched_at=fetched_at,
                              registros=58, descartados=42, total_elements=100)
        _sembrar_recogida(conn, "2025-03-05", fetched_at="2026-09-14T10:00:00Z",
                          pagina=0, page_size=100,
                          registros=90, descartados=10, total_elements=150)
        _sembrar_recogida(conn, "2025-03-05", fetched_at="2026-09-14T10:00:05Z",
                          pagina=1, page_size=100,
                          registros=40, descartados=10, total_elements=150)
        _sembrar_recogida(conn, "2025-03-05", fetched_at="2026-09-23T11:00:00Z",
                          pagina=0, page_size=200,
                          registros=140, descartados=11, total_elements=151)
        _sembrar_recogida(conn, "2025-03-06", fetched_at="2026-09-14T10:00:00Z",
                          registros=30, descartados=3, total_elements=33)

        filas = _descartes_de_l0(conn)
        ventanas = ("2025-03-03", "2025-03-04", "2025-03-05", "2025-03-06")
        assert set(filas) == {None, *ventanas}
        esperadas = {}
        for ventana in ventanas:
            python = cobertura(conn, ventana=ventana)
            esperadas[ventana] = (
                Decimal(python["descartados"]),
                Decimal(python["recibidos"]),
            )
            assert filas[ventana] == esperadas[ventana], ventana
        assert filas[None] == (
            sum(numerador for numerador, _ in esperadas.values()),
            sum(denominador for _, denominador in esperadas.values()),
        )
        # Las cifras que la regla da, escritas a mano: si `cobertura()`
        # cambiase de regla, este test no debe seguir verde por seguirla.
        assert esperadas == {
            "2025-03-03": (Decimal("8"), Decimal("151")),
            "2025-03-04": (Decimal("42"), Decimal("100")),
            "2025-03-05": (Decimal("11"), Decimal("151")),
            "2025-03-06": (Decimal("3"), Decimal("33")),
        }

    def test_la_deduplicacion_no_cruza_endpoints(self, conn):
        # S8b-C5. La misma `(ventana, page_size, pagina)` bajo dos
        # `endpoint`: son dos páginas, y las dos cuentan. `'concesiones'` es
        # el valor sintético que siembran los tests anteriores; hoy 5433 sólo
        # tiene `concesiones/busqueda`.
        _sembrar_recogida(conn, "2025-02-06", fetched_at="2026-09-14T10:00:00Z",
                          registros=20, descartados=2, total_elements=22)
        _sembrar_recogida(conn, "2025-02-06", fetched_at="2026-09-14T10:00:00Z",
                          endpoint="concesiones",
                          registros=30, descartados=3, total_elements=33)
        filas = _descartes_de_l0(conn)
        assert filas["2025-02-06"] == (Decimal("5"), Decimal("55"))
        assert filas[None] == (Decimal("5"), Decimal("55"))

    def test_las_ventanas_suman_la_fila_sin_ventana_con_paginas_re_pedidas(self, conn):
        # C7, con recogidas repetidas: los dos granos siguen siendo el mismo
        # hecho. Una página re-pedida, un re-corte y una ventana sencilla.
        _sembrar_recogida(conn, "2025-02-03", fetched_at="2026-09-14T10:00:00Z",
                          page_size=200,
                          registros=90, descartados=10, total_elements=100)
        _sembrar_recogida(conn, "2025-02-03", fetched_at="2026-09-23T11:00:00Z",
                          page_size=200,
                          registros=95, descartados=11, total_elements=106)
        _sembrar_recogida(conn, "2025-02-05", fetched_at="2026-09-14T10:00:00Z",
                          pagina=1, page_size=100,
                          registros=45, descartados=5, total_elements=150)
        _sembrar_recogida(conn, "2025-02-05", fetched_at="2026-09-23T11:00:00Z",
                          pagina=0, page_size=200,
                          registros=140, descartados=12, total_elements=152)
        _sembrar_recogida(conn, "2025-02-04", fetched_at="2026-09-14T10:00:00Z",
                          registros=40, descartados=2, total_elements=42)
        filas = _descartes_de_l0(conn)
        total = filas.pop(None)
        assert total == (
            sum(numerador for numerador, _ in filas.values()),
            sum(denominador for _, denominador in filas.values()),
        )
        assert total == (Decimal("25"), Decimal("300"))

    def test_con_la_tabla_vacia_sale_cero_de_cero_y_ninguna_ventana(self, conn):
        # Diseño §3: la subconsulta no cambia la forma de la fila total.
        assert _descartes_de_l0(conn) == {None: (Decimal("0"), Decimal("0"))}

    def test_dos_recortes_a_la_misma_hora_desempata_el_id(self, conn):
        # El desempate `id DESC` del recorte `r`, el de `_recorte_vigente`.
        # Dos recortes de 2025-02-07 con el MISMO `fetched_at` (el grano lo
        # admite: difieren en `page_size`); el de 200 se inserta después, así
        # que es el vigente para las dos copias de la regla. Con `id ASC`
        # serviría el de 100 (10 / 100). Cifras sintéticas.
        for page_size, registros, descartados, total in ((100, 90, 10, 100),
                                                         (200, 95, 11, 106)):
            _sembrar_recogida(conn, "2025-02-07", fetched_at="2026-09-23T11:00:00Z",
                              page_size=page_size, registros=registros,
                              descartados=descartados, total_elements=total)
        python = cobertura(conn, ventana="2025-02-07")
        assert (python["page_size"], python["descartados"], python["recibidos"]) == (
            200, 11, 106,
        )
        filas = _descartes_de_l0(conn)
        assert filas["2025-02-07"] == (Decimal("11"), Decimal("106"))
        # La fila de toda la población lleva su propia copia de la
        # subconsulta: con `id ASC` sólo en el paso 1 de ésa, sólo esta
        # aserción se pone roja (segunda verificación de la ronda 2 de la
        # poda, 2026-10-14).
        assert filas[None] == (Decimal("11"), Decimal("106"))

    def test_un_recorte_que_no_cuadra_se_sirve_tal_cual_y_python_se_niega(self, conn):
        # O-S8b-2, fijado como es HOY, no como debería ser: `cobertura()`
        # lanza `CoberturaIrreconciliable` si las páginas vigentes no suman
        # `total_elements`; una vista no puede negarse y suma lo que el
        # recorte tiene. 2025-02-08 declara 150 y sólo se guardó la página 0
        # (90 + 10). Si la decisión del dueño cambia esto, este test es el
        # que tiene que cambiar con ella. Cifras sintéticas.
        _sembrar_recogida(conn, "2025-02-08", fetched_at="2026-09-23T11:00:00Z",
                          registros=90, descartados=10, total_elements=150)
        with pytest.raises(CoberturaIrreconciliable):
            cobertura(conn, ventana="2025-02-08")
        assert _descartes_de_l0(conn)["2025-02-08"] == (Decimal("10"), Decimal("100"))


# ------------------------- varios adjudicatarios en un lote (0029, S9c)

#: Dos órganos sintéticos: el de la base de `_sembrar_contratos` y otro.
ORGANO_UNO = "Q2826000H"
ORGANO_DOS = "S2801213F"

#: Cada caso del diseño §2.2, sintético a propósito: `(documento, lote, NIF,
#: nombre, importe, órgano, procedimiento)`. El reparto del dinero, lote a
#: lote, va en el docstring de `_sembrar_cada_caso`.
CADA_CASO = (
    # un adjudicatario con clave, en un anuncio sin lotes
    ("BOE-B-2025-8101", None, "A08435356", "ALFA, S.A.", "1000.00", ORGANO_UNO, "1"),
    # uno sin clave: NIF nulo; y otro, enmascarado
    ("BOE-B-2025-8102", "1", None, "PERSONA SIN NIF", "70.00", ORGANO_UNO, "1"),
    ("BOE-B-2025-8102", "2", "****6603*", "PERSONA ENMASCARADA", "30.00", ORGANO_UNO, "1"),
    # compartido entre dos con clave y una máscara, el mismo techo para los
    # tres (como 2696)
    ("BOE-B-2025-8103", "1", "B96863766", "BETA, S.L.", "500.00", ORGANO_UNO, "3"),
    ("BOE-B-2025-8103", "1", "A08435356", "ALFA, S.A.", "500.00", ORGANO_UNO, "3"),
    ("BOE-B-2025-8103", "1", "****1234*", "PERSONA TRES", "500.00", ORGANO_UNO, "3"),
    # compartido con dos importes distintos (como 1075 lote 1)
    ("BOE-B-2025-8103", "2", "B96863766", "BETA, S.L.", "200.00", ORGANO_UNO, "3"),
    ("BOE-B-2025-8103", "2", "A08435356", "ALFA, S.A.", "250.00", ORGANO_UNO, "3"),
    # compartido sin ninguna clave (DS9c-5), sin procedimiento
    ("BOE-B-2025-8104", "1", None, "PERSONA UNO", "40.00", ORGANO_UNO, None),
    ("BOE-B-2025-8104", "1", "****0001*", "PERSONA DOS", "40.00", ORGANO_UNO, None),
    # a 0,00: uno solo, y uno compartido
    ("BOE-B-2025-8105", "1", "A08435356", "ALFA, S.A.", "0.00", ORGANO_UNO, "1"),
    ("BOE-B-2025-8105", "2", "B96863766", "BETA, S.L.", "0.00", ORGANO_UNO, "1"),
    ("BOE-B-2025-8105", "2", "A08435356", "ALFA, S.A.", "0.00", ORGANO_UNO, "1"),
    # el otro órgano: uno con clave sin lotes, y uno compartido con una
    # máscara cuyo nombre va antes que el NIF en `COLLATE "C"`: el
    # representante del lote es la fila SIN clave, y el lote no es `sin
    # clave` (tiene un adjudicatario con NIF)
    ("BOE-B-2025-8106", None, "B96863766", "BETA, S.L.", "300.00", ORGANO_DOS, "1"),
    ("BOE-B-2025-8107", "1", "B96863766", "BETA, S.L.", "800.00", ORGANO_DOS, "3"),
    ("BOE-B-2025-8107", "1", "****9999*", "ACEITES CUATRO", "800.00", ORGANO_DOS, "3"),
)

#: Un adjudicatario retirado de un lote que sigue vivo (8103 lote 1): su
#: versión está cerrada y ninguna vigente la sustituye.
RETIRADO_DE_UN_LOTE_VIVO = (
    "BOE-B-2025-8103", "1", "B84840685", "GAMMA, S.L.", "9999.00", ORGANO_UNO, "3",
)


def _adjudicacion(i: int, caso: tuple, **cambios) -> dict:
    """Una fila de `contrato` con todas las columnas que `_sembrar_contratos`
    toma de la primera.

    Por qué todas: `_sembrar_contratos` saca la lista de columnas de la
    primera fila, así que el procedimiento y `valid_from`/`valid_to` van en
    todas o en ninguna (una versión cerrada detrás de una vigente perdería
    su `valid_to` en silencio)."""
    documento_id, lote, nif, nombre, importe, organo, procedimiento = caso
    fila = {
        "documento_id": documento_id, "lote": lote,
        "nif_adjudicatario": nif, "adjudicatario_raw": nombre,
        "importe_adjudicacion": Decimal(importe), "nif_organo": organo,
        "departamento_codigo": "4335" if organo == ORGANO_UNO else "ZZZZZ",
        "procedimiento_codigo": procedimiento,
        "procedimiento_raw": {"1": "Abierto", "3": "Negociado sin publicidad"}.get(
            procedimiento
        ),
        "fila_hash": f"{81_000 + i:064x}",
        "valid_from": "2026-09-14",
        "valid_to": None,
    }
    fila.update(cambios)
    return fila


def _sembrar_cada_caso(conn) -> None:
    """Los 16 contratos vigentes de `CADA_CASO`, y la versión cerrada de
    `RETIRADO_DE_UN_LOTE_VIVO`. Diez lotes; su dinero, una vez por lote:

    ========  =====  =========================  ==========  ========
    anuncio   lote   adjudicatarios             importe     parte
    ========  =====  =========================  ==========  ========
    8101      -      A                          1.000       propio
    8102      1      NIF nulo                   70          sin clave
    8102      2      máscara                    30          sin clave
    8103      1      B, A, máscara              500         compartido
    8103      2      B (200), A (250)           250         compartido
    8104      1      NIF nulo, máscara          40          sin clave
    8105      1      A                          0           propio
    8105      2      B, A                       0           compartido
    8106      -      B                          300         propio
    8107      1      B, máscara                 800         compartido
    ========  =====  =========================  ==========  ========

    Órgano uno (8101-8105): propio 1.000, sin clave 140, compartido 750,
    total 1.890. Órgano dos (8106-8107): propio 300, compartido 800, total
    1.100. Todo: propio 1.300 + sin clave 140 + compartido 1.550 = 2.990.

    Por qué sintético y no la fixtura: la fixtura real no trae un lote
    compartido sin ninguna clave, ni uno a 0,00, ni uno cuyo representante
    sea una máscara; aquí cada caso del diseño §2.2 está una vez, con
    importes distintos para que una suma equivocada no cuadre por azar."""
    _sembrar_contratos(
        conn,
        [_adjudicacion(i, caso) for i, caso in enumerate(CADA_CASO)]
        + [_adjudicacion(len(CADA_CASO), RETIRADO_DE_UN_LOTE_VIVO,
                         valid_from="2026-09-14", valid_to="2026-09-23")],
    )


def _par_de_cobertura(conn, figura: str, libro: str = "contratos"):
    """`(numerador, denominador, poblacion)` de una fila sin ventana.

    Por qué la población va en el par: una cifra de `v_cobertura` sólo se
    lee con su población al lado."""
    return _fila(
        conn,
        "SELECT numerador, denominador, poblacion FROM v_cobertura"
        " WHERE libro = %s AND figura = %s AND ventana IS NULL",
        (libro, figura),
    )


class TestVAdjudicacionNombraElLote:
    """Las cinco columnas que `0029` añade a `v_adjudicacion` (diseño §2.2)."""

    def test_las_cinco_columnas_en_cada_fila(self, conn):
        _sembrar_cada_caso(conn)
        filas = _todo(
            conn,
            "SELECT documento_id, coalesce(lote, '-'), adjudicatario_raw,"
            "       adjudicatarios_del_lote, importe_lote, representa_al_lote,"
            "       lote_sin_clave, importe_propio"
            "  FROM v_adjudicacion"
            " ORDER BY documento_id, coalesce(lote, '-'), adjudicatario_raw COLLATE \"C\"",
        )
        d = Decimal
        assert filas == [
            ("BOE-B-2025-8101", "-", "ALFA, S.A.", 1, d("1000.00"), True, False, d("1000.00")),
            ("BOE-B-2025-8102", "1", "PERSONA SIN NIF", 1, d("70.00"), True, True, d("70.00")),
            ("BOE-B-2025-8102", "2", "PERSONA ENMASCARADA", 1, d("30.00"), True, True, d("30.00")),
            # El representante es la clave más baja: `A08435356` < `B96863766`
            # < el nombre de la máscara. La versión cerrada de GAMMA (9.999)
            # no entra ni en la cuenta ni en el importe del lote.
            ("BOE-B-2025-8103", "1", "ALFA, S.A.", 3, d("500.00"), True, False, None),
            ("BOE-B-2025-8103", "1", "BETA, S.L.", 3, d("500.00"), False, False, None),
            ("BOE-B-2025-8103", "1", "PERSONA TRES", 3, d("500.00"), False, False, None),
            # El importe del lote es el mayor de sus filas vigentes, en las dos.
            ("BOE-B-2025-8103", "2", "ALFA, S.A.", 2, d("250.00"), True, False, None),
            ("BOE-B-2025-8103", "2", "BETA, S.L.", 2, d("250.00"), False, False, None),
            # Sin ninguna clave: la clave es el nombre, y "PERSONA DOS" <
            # "PERSONA UNO".
            ("BOE-B-2025-8104", "1", "PERSONA DOS", 2, d("40.00"), True, True, None),
            ("BOE-B-2025-8104", "1", "PERSONA UNO", 2, d("40.00"), False, True, None),
            ("BOE-B-2025-8105", "1", "ALFA, S.A.", 1, d("0.00"), True, False, d("0.00")),
            ("BOE-B-2025-8105", "2", "ALFA, S.A.", 2, d("0.00"), True, False, None),
            ("BOE-B-2025-8105", "2", "BETA, S.L.", 2, d("0.00"), False, False, None),
            ("BOE-B-2025-8106", "-", "BETA, S.L.", 1, d("300.00"), True, False, d("300.00")),
            # La máscara representa al lote (su clave es su nombre, y
            # "ACEITES CUATRO" < "B96863766"), y el lote no es `sin clave`.
            ("BOE-B-2025-8107", "1", "ACEITES CUATRO", 2, d("800.00"), True, False, None),
            ("BOE-B-2025-8107", "1", "BETA, S.L.", 2, d("800.00"), False, False, None),
        ]

    def test_un_lector_que_filtra_por_adjudicatario_ve_el_lote_entero(self, conn):
        # Las ventanas se calculan antes del `WHERE` de quien lee la vista:
        # filtrar por un NIF no le quita al lote sus otros adjudicatarios.
        _sembrar_cada_caso(conn)
        assert _todo(
            conn,
            "SELECT adjudicatarios_del_lote, importe_lote, representa_al_lote"
            "  FROM v_adjudicacion"
            " WHERE nif_adjudicatario = 'B96863766' AND documento_id = 'BOE-B-2025-8103'"
            " ORDER BY lote",
        ) == [(3, Decimal("500.00"), False), (2, Decimal("250.00"), False)]

    def test_un_representante_por_lote(self, conn):
        _sembrar_cada_caso(conn)
        assert _todo(
            conn,
            "SELECT count(*) FILTER (WHERE representa_al_lote),"
            "       count(DISTINCT (documento_id, coalesce(lote, '-')))"
            "  FROM v_adjudicacion",
        ) == [(10, 10)]


class TestElDineroDeUnLoteCuentaUnaVez:
    """Las filas de `v_cobertura` que `0029` cambia o añade, sobre los diez
    lotes de `_sembrar_cada_caso`."""

    def test_dinero_sin_clave_una_vez_por_lote(self, conn):
        # Sin clave: 8102 (70 + 30) y 8104 (40, una vez y no dos) = 140; no
        # 8107, cuyo representante es una máscara pero que tiene un NIF.
        # Total: 2.990 (docstring de `_sembrar_cada_caso`), no la suma por
        # fila (5.030).
        _sembrar_cada_caso(conn)
        assert _par_de_cobertura(conn, "dinero sin clave") == (
            Decimal("140.00"), Decimal("2990.00"),
            "euros adjudicados vigentes, una vez por lote",
        )

    def test_dinero_en_lotes_compartidos(self, conn):
        # 8103 lote 1 (500) + lote 2 (250) + 8105 lote 2 (0) + 8107 (800);
        # 8104 no, que no tiene ninguna clave y es `sin clave` (DS9c-5).
        _sembrar_cada_caso(conn)
        assert _par_de_cobertura(conn, "dinero en lotes compartidos") == (
            Decimal("1550.00"), Decimal("2990.00"),
            "euros adjudicados vigentes, una vez por lote (un lote compartido"
            " sin ninguna clave cuenta en dinero sin clave)",
        )

    def test_lote_con_varios_adjudicatarios(self, conn):
        # 8103 (dos lotes), 8104, 8105 lote 2 y 8107: cinco de diez.
        _sembrar_cada_caso(conn)
        assert _par_de_cobertura(conn, "lote con varios adjudicatarios") == (
            Decimal("5"), Decimal("10"), "lotes vigentes",
        )

    def test_lote_sin_procedimiento_cuenta_lotes(self, conn):
        # 8104: un lote de dos adjudicatarios es un lote.
        _sembrar_cada_caso(conn)
        assert _par_de_cobertura(conn, "lote sin procedimiento") == (
            Decimal("1"), Decimal("10"), "lotes vigentes",
        )

    def test_lote_a_cero_cuenta_lotes(self, conn):
        # 8105 lote 1 y lote 2: dos lotes, no tres filas.
        _sembrar_cada_caso(conn)
        assert _par_de_cobertura(conn, "lote adjudicado en 0,00 euros") == (
            Decimal("2"), Decimal("10"), "lotes vigentes",
        )

    def test_las_filas_de_contratos_vigentes_siguen_contando_filas(self, conn):
        # Cada adjudicatario de un lote es su propio contrato: 16 filas
        # vigentes, seis sin clave (8102 dos, la máscara de 8103, 8104 dos,
        # la de 8107).
        _sembrar_cada_caso(conn)
        assert _par_de_cobertura(conn, "adjudicatario sin clave") == (
            Decimal("6"), Decimal("16"), "contratos vigentes",
        )
        assert _par_de_cobertura(conn, "contrato sin comprador")[:2] == (
            Decimal("0"), Decimal("16"),
        )


class TestLoRetiradoDeUnLote:
    """`registros retirados` al grano de la clave; `dinero retirado` al del
    lote (DS9c-9)."""

    def test_retirar_un_adjudicatario_de_un_lote_vivo_no_retira_dinero(self, conn):
        # GAMMA salió de 8103 lote 1 y los otros tres siguen: una clave
        # retirada de 17 vistas, y ningún euro retirado.
        _sembrar_cada_caso(conn)
        assert _par_de_cobertura(conn, "registros retirados") == (
            Decimal("1"), Decimal("17"),
            "adjudicaciones del BOE vistas alguna vez (documento, lote y adjudicatario)",
        )
        assert _par_de_cobertura(conn, "dinero retirado")[:2] == (
            Decimal("0"), Decimal("2990.00"),
        )

    def test_un_lote_sin_ninguna_clave_vigente_cuenta_una_vez_por_su_mayor_ultima_version(
        self, conn
    ):
        # 8201 lote 1: A tuvo 500 y luego 100; B, 300; las dos claves están
        # cerradas. El lote retirado vale 300: la mayor de las ÚLTIMAS
        # versiones de sus claves -- ni 500 (una versión vieja), ni 400 (la
        # suma). 8202, vigente, vale 1.000. Retiradas: las dos claves de
        # 8201, de tres vistas.
        retirado = ("BOE-B-2025-8201", "1")
        _sembrar_contratos(
            conn,
            [
                _adjudicacion(0, (*retirado, "A08435356", "ALFA, S.A.", "500.00", ORGANO_UNO, "1"),
                              valid_from="2026-09-10", valid_to="2026-09-12"),
                _adjudicacion(1, (*retirado, "A08435356", "ALFA, S.A.", "100.00", ORGANO_UNO, "1"),
                              valid_from="2026-09-12", valid_to="2026-09-20"),
                _adjudicacion(2, (*retirado, "B96863766", "BETA, S.L.", "300.00", ORGANO_UNO, "1"),
                              valid_from="2026-09-12", valid_to="2026-09-20"),
                _adjudicacion(3, ("BOE-B-2025-8202", None, "A08435356", "ALFA, S.A.",
                                  "1000.00", ORGANO_UNO, "1")),
            ],
        )
        assert _par_de_cobertura(conn, "registros retirados")[:2] == (Decimal("2"), Decimal("3"))
        assert _par_de_cobertura(conn, "dinero retirado") == (
            Decimal("300.00"), Decimal("1300.00"),
            "euros adjudicados vigentes una vez por lote, mas los de la ultima version"
            " de cada lote retirado",
        )


# ------------------------- la cuota de cuarentena cuenta anuncios (0030, S9e)

VENTANA_S9E = "2025-01-15"

#: Los seis anuncios de `_sembrar_los_seis_anuncios`, con el nombre de la letra
#: con la que el diseño los cuenta. Sintéticos a propósito.
ANUNCIO_A = "BOE-B-2025-7101"   # cuarentena abierta, ningún contrato
ANUNCIO_B = "BOE-B-2025-7102"   # un contrato vigente y cuarentena abierta
ANUNCIO_C = "BOE-B-2025-7103"   # limpio: sólo contratos (dos lotes)
ANUNCIO_D = "BOE-B-2025-7104"   # contrato de una pasada anterior y cuarentena de parser
ANUNCIO_E = "BOE-B-2025-7105"   # cuarentena resuelta, ningún contrato
ANUNCIO_F = "BOE-B-2025-7106"   # contrato vigente y cuarentena resuelta


def _anclar_anuncio(conn, documento_id: str):
    """Deja el documento en L0 (la FK de `contrato_cuarentena` lo exige) y
    devuelve su `fetched_at`."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO l0_documentos (fuente, endpoint, ventana, documento_id,"
            " contenido, content_hash, source_url, parser_version)"
            " VALUES ('boe', 'anuncio', %s, %s, '<xml/>', %s, %s, %s)"
            " RETURNING fetched_at",
            (VENTANA_S9E, documento_id, hashlib.sha256(documento_id.encode()).hexdigest(), SOURCE_URL,
             PARSER_VERSION),
        )
        (fetched_at,) = cur.fetchone()
    conn.commit()
    return fetched_at


def _guardar_lote(conn, documento_id: str, lote: str | None, fetched_at) -> None:
    desenlace = db_contratos.guardar_contrato(
        conn,
        Contrato(
            documento_id=documento_id, lote=lote,
            adjudicatario_raw="Suministros de Prueba, S.A.", nif_adjudicatario="A08435356",
            importe_adjudicacion=Decimal("1000.00"), nif_organo="Q2826000H",
            organo_raw="ORGANO DE PRUEBA", nuts_organo="ES300",
            departamento_codigo="E05108", departamento_raw="MINISTERIO DE PRUEBA",
            procedimiento_codigo="1", procedimiento_raw="Abierto",
            tipo_contrato_codigo="1", tipo_contrato_raw="Suministros",
            cpv_codigos=None, cpv_raw=None, es_pyme=None,
            fila_hash=hashlib.sha256(f"{documento_id}/{lote}".encode()).hexdigest(),
        ),
        source_url=SOURCE_URL, fetched_at=fetched_at,
    )
    assert desenlace == db_contratos.CONTRATO_NUEVO


def _cuarentenar_anuncio(conn, documento_id: str, invariante: str, fetched_at) -> None:
    db_contratos.poner_en_cuarentena(
        conn,
        ContratoEnCuarentena(documento_id, invariante, "sintetico", None),
        fuente="boe", endpoint="anuncio", ventana=VENTANA_S9E, fetched_at=fetched_at,
    )


def _sembrar_los_seis_anuncios(conn) -> None:
    """Seis anuncios, por los caminos reales de `db/contratos.py`:

    - A: cuarentena abierta, ningún contrato (todos sus lotes rechazados).
    - B: un contrato vigente y una cuarentena `contrato_incoherente` abierta
      (escrito en parte, S9b).
    - C: limpio, dos lotes vigentes y nada en cuarentena.
    - D: un contrato vigente de una pasada anterior y una cuarentena de
      parser abierta de una posterior (versión vieja que sigue vigente).
    - E: sólo una cuarentena, resuelta.
    - F: un contrato vigente y una cuarentena resuelta.
    """
    cargado = {
        d: _anclar_anuncio(conn, d)
        for d in (ANUNCIO_A, ANUNCIO_B, ANUNCIO_C, ANUNCIO_D, ANUNCIO_E, ANUNCIO_F)
    }
    _cuarentenar_anuncio(conn, ANUNCIO_A, "sin_importe", cargado[ANUNCIO_A])
    _guardar_lote(conn, ANUNCIO_B, "1", cargado[ANUNCIO_B])
    _cuarentenar_anuncio(conn, ANUNCIO_B, "contrato_incoherente", cargado[ANUNCIO_B])
    _guardar_lote(conn, ANUNCIO_C, "1", cargado[ANUNCIO_C])
    _guardar_lote(conn, ANUNCIO_C, "2", cargado[ANUNCIO_C])
    _guardar_lote(conn, ANUNCIO_D, None, cargado[ANUNCIO_D])
    _cuarentenar_anuncio(conn, ANUNCIO_D, "sin_adjudicatarios", cargado[ANUNCIO_D])
    _cuarentenar_anuncio(conn, ANUNCIO_E, "xml_ilegible", cargado[ANUNCIO_E])
    assert db_contratos.marcar_cuarentena_resuelta(
        conn, ventana=VENTANA_S9E, documento_id=ANUNCIO_E
    ) == 1
    _guardar_lote(conn, ANUNCIO_F, None, cargado[ANUNCIO_F])
    _cuarentenar_anuncio(conn, ANUNCIO_F, "sin_importe", cargado[ANUNCIO_F])
    assert db_contratos.marcar_cuarentena_resuelta(
        conn, ventana=VENTANA_S9E, documento_id=ANUNCIO_F
    ) == 1


class TestLaCuarentenaDeContratosCuentaCadaAnuncioUnaVez:
    """`0030` (S9e): `cuarentena` es una cuota sobre anuncios, cada uno una
    vez, y su compañera nombra los que siguen con contrato vigente."""

    def test_la_cuarentena_cuenta_cada_anuncio_una_vez(self, conn):
        # Derivado de la fixture, no de una corrida:
        #   con contrato vigente: B, C, D, F        (4)
        #   en cuarentena abierta: A, B, D          (3)   <- numerador
        #   intentados (unión): A, B, C, D, F       (5)   <- denominador
        # E no cuenta (cuarentena resuelta y sin contrato); F cuenta sólo por
        # su contrato (su cuarentena está resuelta). La fórmula de `0029`
        # sumaba 4 + 3 = 7 y contaba B y D dos veces.
        _sembrar_los_seis_anuncios(conn)
        assert _par_de_cobertura(conn, "cuarentena") == (
            Decimal("3"), Decimal("5"),
            "anuncios del BOE intentados (con contrato vigente o cuarentena abierta,"
            " cada uno una vez)",
        )

    def test_la_companera_nombra_los_que_siguen_con_contrato_vigente(self, conn):
        # De los tres abiertos (A, B, D), tienen algún contrato vigente B y D
        # (B por su lote escrito, D por la versión de una pasada anterior);
        # A no. F tiene contrato pero su cuarentena está resuelta: no cuenta.
        _sembrar_los_seis_anuncios(conn)
        assert _par_de_cobertura(conn, "cuarentena con contrato vigente") == (
            Decimal("2"), Decimal("3"),
            "anuncios en cuarentena abierta (con algun contrato vigente: lotes escritos"
            " en esta u otra pasada, o versiones anteriores que siguen vigentes)",
        )

    def test_sin_cuarentena_abierta_la_companera_es_cero_entre_cero(self, conn):
        # Los seis anuncios, con las cuarentenas abiertas (A, B, D) resueltas
        # a mano: no queda ninguna abierta.
        #   cuarentena: numerador 0; intentados = los que tienen contrato
        #   vigente = B, C, D, F = 4 (A y E no tienen contrato y ya no están
        #   abiertos).
        #   compañera: 0 / 0 (`cobertura` lo imprime `sin denominador`).
        _sembrar_los_seis_anuncios(conn)
        # Por su función y no por un `UPDATE` a mano: el cierre que hace el
        # pipeline es `marcar_cuarentena_resuelta`, y es el que la prueba debe
        # ejercer.
        for anuncio in (ANUNCIO_A, ANUNCIO_B, ANUNCIO_D):
            assert db_contratos.marcar_cuarentena_resuelta(
                conn, ventana=VENTANA_S9E, documento_id=anuncio
            ) == 1
        assert _par_de_cobertura(conn, "cuarentena")[:2] == (Decimal("0"), Decimal("4"))
        assert _par_de_cobertura(conn, "cuarentena con contrato vigente")[:2] == (
            Decimal("0"), Decimal("0"),
        )

    def test_una_cuarentena_resuelta_sin_contrato_no_entra_en_ningun_termino(self, conn):
        # Sólo E: una cuarentena resuelta y ningún contrato. Ni intentado ni
        # abierto: 0 / 0.
        e = _anclar_anuncio(conn, ANUNCIO_E)
        _cuarentenar_anuncio(conn, ANUNCIO_E, "xml_ilegible", e)
        db_contratos.marcar_cuarentena_resuelta(conn, ventana=VENTANA_S9E, documento_id=ANUNCIO_E)
        assert _par_de_cobertura(conn, "cuarentena")[:2] == (Decimal("0"), Decimal("0"))
        assert _par_de_cobertura(conn, "cuarentena con contrato vigente")[:2] == (
            Decimal("0"), Decimal("0"),
        )


# ----------------- dinero retirado desempata la última versión (0031, S9f)

#: `(importe de la primera versión, importe de la segunda, cuál es de longitud cero)`.
#: La segunda se inserta después y tiene el `version_id` mayor; su importe es
#: unas veces el mayor y otras el menor, para que la cifra esperada siga el
#: orden de inserción y no el importe.
DESEMPATES = [
    pytest.param(Decimal("500.00"), Decimal("100.00"), "segunda", id="la-segunda-es-la-menor"),
    pytest.param(Decimal("100.00"), Decimal("500.00"), "segunda", id="la-segunda-es-la-mayor"),
    pytest.param(Decimal("500.00"), Decimal("100.00"), "primera", id="la-primera-es-de-longitud-cero"),
    pytest.param(Decimal("100.00"), Decimal("500.00"), "primera", id="la-primera-de-longitud-cero-es-la-menor"),
]

#: Instante común a las dos versiones de la clave; `0031` decide entre ellas
#: sólo por `version_id`, porque `valid_from` empata.
EMPATE_VALID_FROM = "2026-09-14"


def _dos_versiones_con_el_mismo_valid_from(primera, segunda, de_longitud_cero):
    """`(valid_from, valid_to)` de cada una de las dos versiones cerradas.

    Una es de longitud cero (`valid_to = valid_from`), que la CHECK
    `valid_to >= valid_from` admite; la otra dura dos días."""
    cero = (EMPATE_VALID_FROM, EMPATE_VALID_FROM)
    larga = (EMPATE_VALID_FROM, "2026-09-16")
    return (cero, larga) if de_longitud_cero == "primera" else (larga, cero)


class TestDineroRetiradoDesempataLaUltimaVersionPorVersionId:
    """`0031` (S9f): dos versiones cerradas de una clave que comparten
    `valid_from` -- una de ellas de longitud cero -- y sin versión vigente.
    La "última" es la de mayor `version_id`, la insertada después.

    Por qué `INSERT` directo con `valid_from`/`valid_to` explícitos y no una
    función del repositorio: ninguna escribe una versión de longitud cero
    (`db/concesiones_versionadas.py` y `db/contratos.py` cierran una versión
    cuando llega la siguiente, con `valid_to = now()`), así que ese estado
    sólo se construye a mano; las tablas son las reales y todas sus CHECK
    corren."""

    @pytest.mark.parametrize("primera, segunda, de_longitud_cero", DESEMPATES)
    def test_concesiones_gana_la_version_insertada_despues(
        self, conn, primera, segunda, de_longitud_cero
    ):
        (desde1, hasta1), (desde2, hasta2) = _dos_versiones_con_el_mismo_valid_from(
            primera, segunda, de_longitud_cero
        )
        _sembrar_concesiones(
            conn,
            [
                {"cod_concesion": "V31", "importe": primera, "ayuda_equivalente": primera,
                 "valid_from": desde1, "valid_to": hasta1},
                {"cod_concesion": "V31", "importe": segunda, "ayuda_equivalente": segunda,
                 "valid_from": desde2, "valid_to": hasta2},
            ],
        )
        ids = _todo(conn, "SELECT version_id FROM concesion ORDER BY version_id")
        assert ids[0][0] < ids[1][0]
        assert _par_de_cobertura(conn, "dinero retirado", "concesiones")[:2] == (
            segunda, segunda,
        )

    @pytest.mark.parametrize("primera, segunda, de_longitud_cero", DESEMPATES)
    def test_contratos_gana_la_version_insertada_despues(
        self, conn, primera, segunda, de_longitud_cero
    ):
        (desde1, hasta1), (desde2, hasta2) = _dos_versiones_con_el_mismo_valid_from(
            primera, segunda, de_longitud_cero
        )
        caso = ("BOE-B-2025-8301", "1", "A08435356", "ALFA, S.A.", "0", ORGANO_UNO, "1")
        _sembrar_contratos(
            conn,
            [
                _adjudicacion(0, caso, importe_adjudicacion=primera,
                              valid_from=desde1, valid_to=hasta1),
                _adjudicacion(1, caso, importe_adjudicacion=segunda,
                              valid_from=desde2, valid_to=hasta2),
            ],
        )
        ids = _todo(conn, "SELECT version_id FROM contrato ORDER BY version_id")
        assert ids[0][0] < ids[1][0]
        assert _par_de_cobertura(conn, "dinero retirado")[:2] == (segunda, segunda)

    # `version_id` sólo DESEMPATA: decide `valid_from`. Aquí la versión
    # insertada después (mayor `version_id`) es la más antigua, así que la
    # última es la otra. Con `version_id DESC` delante de `valid_from DESC`
    # en cualquiera de las dos filas, la tanda entera seguía verde (segunda
    # verificación de los borrados de la ronda 2 de la poda, 2026-10-14).
    RECIENTE, ANTIGUA = ("2026-09-14", "2026-09-16"), ("2026-09-10", "2026-09-12")

    def test_concesiones_decide_valid_from_antes_que_version_id(self, conn):
        _sembrar_concesiones(
            conn,
            [
                {"cod_concesion": "V31", "importe": Decimal("500.00"),
                 "ayuda_equivalente": Decimal("500.00"),
                 "valid_from": self.RECIENTE[0], "valid_to": self.RECIENTE[1]},
                {"cod_concesion": "V31", "importe": Decimal("100.00"),
                 "ayuda_equivalente": Decimal("100.00"),
                 "valid_from": self.ANTIGUA[0], "valid_to": self.ANTIGUA[1]},
            ],
        )
        assert _par_de_cobertura(conn, "dinero retirado", "concesiones")[:2] == (
            Decimal("500.00"), Decimal("500.00"),
        )

    def test_contratos_decide_valid_from_antes_que_version_id(self, conn):
        caso = ("BOE-B-2025-8301", "1", "A08435356", "ALFA, S.A.", "0", ORGANO_UNO, "1")
        _sembrar_contratos(
            conn,
            [
                _adjudicacion(0, caso, importe_adjudicacion=Decimal("500.00"),
                              valid_from=self.RECIENTE[0], valid_to=self.RECIENTE[1]),
                _adjudicacion(1, caso, importe_adjudicacion=Decimal("100.00"),
                              valid_from=self.ANTIGUA[0], valid_to=self.ANTIGUA[1]),
            ],
        )
        assert _par_de_cobertura(conn, "dinero retirado")[:2] == (
            Decimal("500.00"), Decimal("500.00"),
        )


# ------------- cada registro de BDNS cuenta una vez (0032, B3) y el reflejo de L0 (B4)

VENTANA_B3 = "2025-01-15"

#: Dos observaciones de una misma página: la de antes de re-paginar y la de
#: después. Explícitas porque `(..., pagina, fetched_at)` es el grano de L0.
OBSERVACION_VIEJA = "2026-09-14T10:00:00Z"
OBSERVACION_NUEVA = "2026-09-23T11:00:00Z"


def _cuarentenar_registro(
    conn,
    *,
    id_origen: int | None,
    fetched_at: str,
    ventana: str = VENTANA_B3,
    page_size: int = 100,
    pagina: int = 0,
    posicion: int = 0,
    parser_version: str = PARSER_VERSION,
    resuelta: bool = False,
) -> None:
    """Una fila de `cuarentena` sobre una página ya sembrada en L0 (la FK lo
    exige), abierta o resuelta. Por INSERT, como el resto de este fichero:
    lo que se prueba es la vista, no el conductor que las escribe."""
    conn.execute(
        "INSERT INTO cuarentena (fuente, endpoint, ventana, page_size, pagina,"
        " fetched_at, posicion, id_origen, invariante, detalle, parser_version,"
        " resuelta_en) VALUES ('bdns', %s, %s, %s, %s, %s, %s, %s,"
        " 'valor_fuera_de_rango', 'sintetico', %s,"
        " CASE WHEN %s THEN now() + interval '1 day' END)",
        (ENDPOINT_CONCESIONES, ventana, page_size, pagina, fetched_at, posicion,
         id_origen, parser_version, resuelta),
    )


def _registros_de_bdns(conn) -> tuple[set, set, set]:
    """Lo que la vista tiene que contar, contado en Python y no con su SQL:
    `(con_vigente, abiertos, ids_vigentes)`. Un registro es `(ventana, id)` o,
    sin `id`, `(ventana, sus coordenadas de L0)` -- el parser NO es parte de él."""
    vigentes = _todo(conn, "SELECT id, fecha_concesion FROM concesion WHERE valid_to IS NULL")
    con_vigente = {(fecha.isoformat(), ("id", id_)) for id_, fecha in vigentes}
    abiertos = {
        (ventana, ("id", id_origen) if id_origen is not None
         else ("l0", page_size, pagina, fetched_at, posicion))
        for ventana, id_origen, page_size, pagina, fetched_at, posicion in _todo(
            conn,
            "SELECT ventana, id_origen, page_size, pagina, fetched_at, posicion"
            " FROM cuarentena WHERE resuelta_en IS NULL",
        )
    }
    return con_vigente, abiertos, {id_ for id_, _ in vigentes}


def _cuarentena_esperada(conn) -> tuple[Decimal, Decimal]:
    con_vigente, abiertos, _ = _registros_de_bdns(conn)
    return Decimal(len(abiertos)), Decimal(len(con_vigente | abiertos))


def _companera_esperada(conn) -> tuple[Decimal, Decimal]:
    _, abiertos, ids_vigentes = _registros_de_bdns(conn)
    con_version = {r for r in abiertos if r[1][0] == "id" and r[1][1] in ids_vigentes}
    return Decimal(len(con_version)), Decimal(len(abiertos))


class TestCadaRegistroDeBdnsCuentaUnaVez:
    """`0032` (B3, DR-4): `concesiones / cuarentena` cuenta REGISTROS, no
    filas. El grano de `cuarentena` lleva la observación y el parser, así que
    un registro que sigue roto tras re-paginar o cambiar de parser tenía una
    fila por cada vez (la base de antes de B3 las dejaba abiertas), y uno con
    su versión anterior vigente en `concesion` entraba dos veces en el
    denominador -- el caso que `0030` arregló para el BOE."""

    def test_un_registro_con_dos_filas_abiertas_cuenta_una_vez(self, conn):
        # 900000 y 900001 vigentes; 777 roto en las dos observaciones de la
        # página, y 778 con una fila resuelta, que no cuenta en nada.
        _sembrar_concesiones(conn, [{"id": 900_000}, {"id": 900_001}])
        for fetched_at in (OBSERVACION_VIEJA, OBSERVACION_NUEVA):
            _sembrar_recogida(conn, VENTANA_B3, fetched_at=fetched_at, registros=3,
                              descartados=0, total_elements=3)
            _cuarentenar_registro(conn, id_origen=777, fetched_at=fetched_at)
        _cuarentenar_registro(conn, id_origen=778, fetched_at=OBSERVACION_NUEVA,
                              posicion=1, resuelta=True)

        fila = _par_de_cobertura(conn, "cuarentena", "concesiones")
        assert fila[:2] == _cuarentena_esperada(conn)
        assert fila == (
            Decimal("1"), Decimal("3"),
            "registros de BDNS intentados (con concesion vigente o cuarentena abierta,"
            " cada uno una vez)",
        )
        # La compañera cuenta los mismos registros abiertos: 777 una vez.
        assert _par_de_cobertura(conn, "cuarentena con concesion vigente", "concesiones")[:2] == (
            _companera_esperada(conn)
        ) == (Decimal("0"), Decimal("1"))

    def test_una_version_vigente_y_su_cuarentena_son_un_solo_registro(self, conn):
        # La versión de una pasada anterior sigue vigente (`ids_cuarentenados`)
        # y las dos observaciones siguientes del mismo registro están en
        # cuarentena (la base de antes de B3 dejaba abiertas las dos): un
        # registro intentado, no tres, y uno con concesión vigente, no dos.
        _sembrar_concesiones(conn, [{"id": 900_000}])
        for fetched_at in (OBSERVACION_VIEJA, OBSERVACION_NUEVA):
            _sembrar_recogida(conn, VENTANA_B3, fetched_at=fetched_at, registros=1,
                              descartados=0, total_elements=1)
            _cuarentenar_registro(conn, id_origen=900_000, fetched_at=fetched_at)

        assert _par_de_cobertura(conn, "cuarentena", "concesiones")[:2] == (
            _cuarentena_esperada(conn)
        ) == (Decimal("1"), Decimal("1"))
        assert _par_de_cobertura(conn, "cuarentena con concesion vigente", "concesiones")[:2] == (
            _companera_esperada(conn)
        ) == (Decimal("1"), Decimal("1"))

    def test_un_registro_sin_id_es_sus_coordenadas_y_no_su_parser(self, conn):
        # Dos registros sin `id` legible (posiciones 0 y 1); el de la 0, con
        # una fila por cada parser. Sin `id` no hay nada que diga que dos
        # posiciones son el mismo registro, y el parser no es parte de él.
        _sembrar_recogida(conn, VENTANA_B3, fetched_at=OBSERVACION_NUEVA, registros=2,
                          descartados=0, total_elements=2)
        _cuarentenar_registro(conn, id_origen=None, fetched_at=OBSERVACION_NUEVA,
                              parser_version="concesiones_l1/viejo")
        _cuarentenar_registro(conn, id_origen=None, fetched_at=OBSERVACION_NUEVA)
        _cuarentenar_registro(conn, id_origen=None, fetched_at=OBSERVACION_NUEVA, posicion=1)

        assert _par_de_cobertura(conn, "cuarentena", "concesiones")[:2] == (
            _cuarentena_esperada(conn)
        ) == (Decimal("2"), Decimal("2"))

    def test_la_companera_nombra_los_que_tienen_concesion_vigente(self, conn):
        # Abiertos: 900000 (vigente), 900001 (sólo una versión cerrada) y 555
        # (nunca escrito). Sólo el primero tiene concesión vigente.
        _sembrar_concesiones(conn, [{"id": 900_000}, {"id": 900_001}])
        conn.execute("UPDATE concesion SET valid_to = valid_from WHERE id = 900001")
        _sembrar_recogida(conn, VENTANA_B3, fetched_at=OBSERVACION_NUEVA, registros=3,
                          descartados=0, total_elements=3)
        for posicion, id_origen in enumerate((900_000, 900_001, 555)):
            _cuarentenar_registro(conn, id_origen=id_origen, fetched_at=OBSERVACION_NUEVA,
                                  posicion=posicion)

        assert _par_de_cobertura(conn, "cuarentena con concesion vigente", "concesiones") == (
            *_companera_esperada(conn),
            "registros de BDNS en cuarentena abierta (con concesion vigente: una version"
            " anterior del registro que sigue en L1)",
        )
        assert _companera_esperada(conn) == (Decimal("1"), Decimal("3"))
        assert _par_de_cobertura(conn, "cuarentena", "concesiones")[:2] == (
            _cuarentena_esperada(conn)
        ) == (Decimal("3"), Decimal("3"))

    def test_sin_cuarentena_abierta_la_companera_es_cero_entre_cero(self, conn):
        _sembrar_concesiones(conn, [{"id": 900_000}])
        assert _par_de_cobertura(conn, "cuarentena con concesion vigente", "concesiones")[:2] == (
            Decimal("0"), Decimal("0"),
        )
        assert _par_de_cobertura(conn, "cuarentena", "concesiones")[:2] == (
            Decimal("0"), Decimal("1"),
        )


def _reflejo_esperado(conn) -> tuple[Decimal, Decimal]:
    """`ventanas de L0 sin reflejo en L1`, contada sin el SQL de la vista: lo
    que L0 sostiene de cada ventana lo dice `paginas_redactadas.cobertura` -- la
    otra copia de la regla del recorte vigente, la que lee la proyección --, y
    lo que L1 sostiene, los registros de `_registros_de_bdns`."""
    con_vigente, abiertos, _ = _registros_de_bdns(conn)
    en_l1: dict[str, int] = {}
    for ventana, _clave in con_vigente | abiertos:
        en_l1[ventana] = en_l1.get(ventana, 0) + 1
    ventanas = [v for (v,) in _todo(conn, "SELECT DISTINCT ventana FROM l0_paginas")]
    sin_reflejo = [
        v for v in ventanas if cobertura(conn, ventana=v)["registros"] != en_l1.get(v, 0)
    ]
    return Decimal(len(sin_reflejo)), Decimal(len(ventanas))


class TestUnaVentanaDeL0SinReflejoEnL1:
    """`0032` (B4, DR-6): cuántas ventanas con páginas en L0 no tienen en L1
    tantos registros como su recorte vigente -- recogidas y nunca proyectadas,
    o proyectadas desde una observación anterior. Es una comparación de
    CUENTAS: dos errores que se compensan pasan, y la población lo dice."""

    def _sembrar_las_siete(self, conn) -> None:
        """Siete ventanas, cada una por un motivo (`n` en L0 frente a `m` en L1):

        - 01-15: 2 = concesión + cuarentena de otro registro         -> reflejada
        - 01-16: 3 frente a nada (recogida, nunca proyectada)        -> SIN reflejo
        - 01-17: 1 = concesión vigente y su cuarentena, UN registro  -> reflejada
        - 01-18: 1 (la última recogida; la vieja traía 2) frente a 2 -> SIN reflejo
        - 01-19: sólo en L1, sin páginas en L0                       -> fuera
        - 01-20: re-cortada de `page_size` 100 a 200: 2 = 2          -> reflejada
        - 01-21: 2 = concesión + registro sin `id` en cuarentena     -> reflejada
        """
        _sembrar_concesiones(conn, [
            {"id": 900_000, "fecha_concesion": "2025-01-15"},
            {"id": 900_001, "fecha_concesion": "2025-01-17"},
            {"id": 900_002, "fecha_concesion": "2025-01-18"},
            {"id": 900_003, "fecha_concesion": "2025-01-18"},
            {"id": 900_004, "fecha_concesion": "2025-01-19"},
            {"id": 900_005, "fecha_concesion": "2025-01-20"},
            {"id": 900_006, "fecha_concesion": "2025-01-20"},
            {"id": 900_007, "fecha_concesion": "2025-01-21"},
        ])
        for ventana, registros in (("2025-01-15", 2), ("2025-01-16", 3),
                                   ("2025-01-17", 1), ("2025-01-21", 2)):
            _sembrar_recogida(conn, ventana, fetched_at=OBSERVACION_NUEVA,
                              registros=registros, descartados=1,
                              total_elements=registros + 1)
        _cuarentenar_registro(conn, ventana="2025-01-15", id_origen=777,
                              fetched_at=OBSERVACION_NUEVA, posicion=1)
        _cuarentenar_registro(conn, ventana="2025-01-17", id_origen=900_001,
                              fetched_at=OBSERVACION_NUEVA)
        _cuarentenar_registro(conn, ventana="2025-01-21", id_origen=None,
                              fetched_at=OBSERVACION_NUEVA, posicion=1)
        _sembrar_recogida(conn, "2025-01-18", fetched_at=OBSERVACION_VIEJA,
                          registros=2, descartados=0, total_elements=2)
        _sembrar_recogida(conn, "2025-01-18", fetched_at=OBSERVACION_NUEVA,
                          registros=1, descartados=0, total_elements=1)
        for pagina in (0, 1):
            _sembrar_recogida(conn, "2025-01-20", fetched_at=OBSERVACION_VIEJA,
                              pagina=pagina, page_size=100, registros=1,
                              descartados=0, total_elements=2)
        _sembrar_recogida(conn, "2025-01-20", fetched_at=OBSERVACION_NUEVA,
                          page_size=200, registros=2, descartados=0, total_elements=2)

    def test_cada_ventana_cuenta_su_recorte_vigente_contra_l1(self, conn):
        self._sembrar_las_siete(conn)
        fila = _par_de_cobertura(conn, "ventanas de L0 sin reflejo en L1", "concesiones")
        assert fila[:2] == _reflejo_esperado(conn)
        assert fila == (
            Decimal("2"), Decimal("6"),
            "ventanas de BDNS con paginas en L0 (compara cuantos registros tiene su"
            " recorte vigente con cuantos tiene L1, concesion vigente o cuarentena"
            " abierta: dos errores que se compensan no se ven, y una ventana cuyo recorte"
            " no cuadra cuenta como sin reflejo)",
        )

    def test_va_sin_ventana_y_con_l0_vacio_es_cero_entre_cero(self, conn):
        _sembrar_concesiones(conn, [{"id": 900_000}])
        filas = _todo(
            conn,
            "SELECT ventana, numerador, denominador FROM v_cobertura"
            " WHERE figura = 'ventanas de L0 sin reflejo en L1'",
        )
        assert filas == [(None, Decimal("0"), Decimal("0"))]


#: Los anuncios de las formalizaciones, sintéticos: la modalidad es lo único
#: que la fila mira del texto, y `anuncios.parsear` los clasifica igual que a
#: uno real (se comprueba en `_formalizaciones_esperadas`).
def _anuncio(modalidad: str, codigo: str = "F") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<documento><metadatos>'
        f'<modalidad codigo="{codigo}">{modalidad}</modalidad></metadatos></documento>'
    )


FORMALIZACION = _anuncio("Formalización contrato")
LICITACION = _anuncio("Licitación", "L")


def _guardar_anuncio(conn, documento_id: str, contenido: str, fetched_at: str,
                     endpoint: str = "anuncio") -> None:
    conn.execute(
        "INSERT INTO l0_documentos (fuente, endpoint, ventana, documento_id, fetched_at,"
        " contenido, content_hash, source_url, parser_version)"
        " VALUES ('boe', %s, %s, %s, %s, %s, %s, %s, %s)",
        (endpoint, VENTANA_B3, documento_id, fetched_at, contenido,
         hashlib.sha256(f"{documento_id}/{fetched_at}".encode()).hexdigest(),
         SOURCE_URL, PARSER_VERSION),
    )


def _cuarentenar_documento(conn, documento_id: str, fetched_at: str, *, resuelta: bool) -> None:
    conn.execute(
        "INSERT INTO contrato_cuarentena (fuente, endpoint, ventana, documento_id,"
        " fetched_at, invariante, detalle, parser_version, resuelta_en)"
        " VALUES ('boe', 'anuncio', %s, %s, %s, 'sin_importe', 'sintetico', %s,"
        " CASE WHEN %s THEN now() + interval '1 day' END)",
        (VENTANA_B3, documento_id, fetched_at, PARSER_VERSION, resuelta),
    )


def _formalizaciones_esperadas(conn) -> tuple[Decimal, Decimal]:
    """La fila contada sin su SQL: la última observación de cada anuncio,
    clasificada por `anuncios.parsear` -- el parser mismo, no su expresión
    regular --, y L1 leído de las dos tablas."""
    ultimas: dict[str, tuple] = {}
    for documento_id, fetched_at, contenido in _todo(
        conn,
        "SELECT documento_id, fetched_at, contenido FROM l0_documentos"
        " WHERE endpoint = 'anuncio'",
    ):
        if documento_id not in ultimas or fetched_at > ultimas[documento_id][0]:
            ultimas[documento_id] = (fetched_at, contenido)
    formalizaciones = set()
    for documento_id, (_, contenido) in ultimas.items():
        try:
            anuncios.parsear(contenido, documento_id)
        except anuncios.NoEsUnaFormalizacion:
            continue
        formalizaciones.add(documento_id)
    en_l1 = {d for (d,) in _todo(conn, "SELECT documento_id FROM contrato WHERE valid_to IS NULL")}
    en_l1 |= {d for (d,) in _todo(
        conn, "SELECT documento_id FROM contrato_cuarentena WHERE resuelta_en IS NULL"
    )}
    return Decimal(len(formalizaciones - en_l1)), Decimal(len(formalizaciones))


class TestUnaFormalizacionDeL0SinContratoNiCuarentena:
    """`0032` (B4, DR-6): de los anuncios cuya última observación en L0 es una
    formalización, cuántos no tienen ni contrato vigente ni cuarentena abierta.
    Toda formalización rinde contratos o una fila de cuarentena
    (`anuncios.parsear` nunca devuelve una lista vacía), así que el numerador es
    0 exactamente cuando L1 sostiene todo lo que L0 adjudica."""

    def _sembrar_los_diez(self, conn) -> None:
        """- 6001: formalización con contrato vigente                    -> cubierta
        - 6002: formalización con cuarentena abierta                     -> cubierta
        - 6003: formalización sin nada en L1                             -> SIN reflejo
        - 6004: licitación                                               -> fuera
        - 6005: formalización con su cuarentena resuelta y nada más      -> SIN reflejo
        - 6006: formalización antes, licitación en su última observación -> fuera
        - 6007: licitación antes, formalización en la última, contrato   -> cubierta
        - 6008: formalización con blancos alrededor de la modalidad      -> SIN reflejo
        - 6009: formalización cuyo único contrato está cerrado           -> SIN reflejo
        - BOE-S: un sumario, aunque su texto dijera formalización        -> fuera"""
        for numero, contenido in ((6001, FORMALIZACION), (6002, FORMALIZACION),
                                  (6003, FORMALIZACION), (6004, LICITACION),
                                  (6005, FORMALIZACION), (6009, FORMALIZACION),
                                  (6008, _anuncio("\n   Formalización contrato \r\n"))):
            _guardar_anuncio(conn, f"BOE-B-2025-{numero}", contenido, OBSERVACION_NUEVA)
        for numero, vieja, nueva in ((6006, FORMALIZACION, LICITACION),
                                     (6007, LICITACION, FORMALIZACION)):
            _guardar_anuncio(conn, f"BOE-B-2025-{numero}", vieja, OBSERVACION_VIEJA)
            _guardar_anuncio(conn, f"BOE-B-2025-{numero}", nueva, OBSERVACION_NUEVA)
        _guardar_anuncio(conn, "BOE-S-2025-15", FORMALIZACION, OBSERVACION_NUEVA,
                         endpoint="sumario")
        # 6006 y 6007 se cruzan a propósito (sin contrato la que deja de ser
        # formalización, con contrato la que pasa a serlo): leer la observación
        # más VIEJA daría otro par, y no el mismo con otros anuncios.
        _sembrar_contratos(conn, [{"documento_id": "BOE-B-2025-6001"},
                                  {"documento_id": "BOE-B-2025-6007"},
                                  {"documento_id": "BOE-B-2025-6009"}])
        conn.execute("UPDATE contrato SET valid_to = now() WHERE documento_id = 'BOE-B-2025-6009'")
        _cuarentenar_documento(conn, "BOE-B-2025-6002", OBSERVACION_NUEVA, resuelta=False)
        _cuarentenar_documento(conn, "BOE-B-2025-6005", OBSERVACION_NUEVA, resuelta=True)

    def test_cuenta_las_formalizaciones_que_l1_no_sostiene(self, conn):
        self._sembrar_los_diez(conn)
        fila = _par_de_cobertura(conn, "formalizaciones de L0 sin contrato ni cuarentena")
        assert fila[:2] == _formalizaciones_esperadas(conn)
        assert fila == (
            Decimal("4"), Decimal("7"),
            "anuncios del BOE en L0 cuya ultima observacion es una formalizacion (la"
            " modalidad que lee el parser)",
        )

    def test_va_sin_ventana_y_con_l0_vacio_es_cero_entre_cero(self, conn):
        _sembrar_contratos(conn, [{}])
        filas = _todo(
            conn,
            "SELECT ventana, numerador, denominador FROM v_cobertura"
            " WHERE figura = 'formalizaciones de L0 sin contrato ni cuarentena'",
        )
        assert filas == [(None, Decimal("0"), Decimal("0"))]
